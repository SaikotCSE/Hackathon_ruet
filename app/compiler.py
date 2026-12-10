"""Compiles spoken rule texts into executable rules with Gemini.

* Texts are compiled once and cached (same text -> same rule, deterministic).
* A ruleset never fails as a whole: a rule that cannot be compiled never matches.
* The outcome (decision, reason, freeze, stop) uses fixed words (Rule Language
  §1.7), so a deterministic parser cross-checks and overrides the LLM's outcome.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
from typing import Any, Optional

from .features import FEATURES
from .keywords import ALIASES, BUILTINS, DECISIONS, EVENT_FIELDS, REASONS
from .prompt import SYSTEM_PROMPT
from .rules import CompiledRule, collect_reads

log = logging.getLogger("nightwatch.compiler")

OPS = {"eq", "neq", "gt", "gte", "lt", "lte", "in", "not_in", "contains_any", "is_missing"}
KNOWN_FACTS = EVENT_FIELDS | BUILTINS | set(FEATURES)

def _csv(*names: str, default: str = "") -> list[str]:
    for n in names:
        v = os.environ.get(n)
        if v:
            return [x.strip() for x in v.split(",") if x.strip()]
    return [x.strip() for x in default.split(",") if x.strip()]


# Failover chain: models are tried in order, keys rotate (503 -> next model, 429 -> next key).
MODELS = _csv("GEMINI_MODELS", "GEMINI_MODEL",
              default="gemini-3.5-flash-lite,gemini-3.5-flash,gemini-3.6-flash,gemini-3.1-flash-lite,gemini-3.8-flash")
MODEL = MODELS[0]
THINKING = os.environ.get("GEMINI_THINKING", "")          # override: budget int | level word
TEMPERATURE = os.environ.get("GEMINI_TEMPERATURE", None)  # override; None = per-model default
CALL_TIMEOUT_S = float(os.environ.get("COMPILE_CALL_TIMEOUT", "15"))
HEDGE_S = float(os.environ.get("COMPILE_HEDGE", "4"))
LLM_DEADLINE_S = float(os.environ.get("COMPILE_LLM_DEADLINE", "25"))
TOTAL_BUDGET_S = float(os.environ.get("COMPILE_TOTAL_BUDGET", "90"))
BATCH = int(os.environ.get("COMPILE_BATCH", "1"))
_ROUND = 0

_CACHE: dict[str, asyncio.Future] = {}
_SEM: Optional[asyncio.Semaphore] = None
_client = None


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

class RulesetHandle:
    def __init__(self, ruleset: dict):
        self.version = ruleset.get("version")
        self.default = ruleset.get("default") or {"decision": "APPROVE", "reason": "NONE"}
        self.rules = []   # (id, priority, future)
        for r in ruleset.get("rules") or []:
            if not isinstance(r, dict) or not r.get("enabled", False):
                continue
            text = r.get("text") or ""
            self.rules.append((r.get("id", ""), r.get("priority", 0), _future_for(text)))

    def entries(self) -> list:
        out = []
        for rid, prio, fut in self.rules:
            rule = fut.result() if fut.done() and not fut.cancelled() else None
            out.append((rid, prio, rule))
        return out

    def ready(self) -> bool:
        return all(f.done() for _, _, f in self.rules)

    async def wait(self, deadline: float) -> None:
        pending = [f for _, _, f in self.rules if not f.done()]
        if not pending:
            return
        timeout = deadline - time.monotonic()
        if timeout > 0:
            await asyncio.wait(pending, timeout=timeout)
        if not self.ready():
            log.warning("ruleset %s: evaluating before all rules compiled", self.version)


def start(ruleset: Any) -> RulesetHandle:
    """Returns a handle at once; compiles uncached texts in the background."""
    if not isinstance(ruleset, dict):
        ruleset = {}
    handle = RulesetHandle(ruleset)
    _flush_new()
    return handle


def seed(text: str, rule: dict) -> None:
    """Pre-load a compiled rule (used by local tests only)."""
    fut = asyncio.get_event_loop().create_future() if text not in _CACHE else _CACHE[text]
    if not fut.done():
        fut.set_result(build_rule(rule, text))
    _CACHE[text] = fut


# ---------------------------------------------------------------------------
# Cache / scheduling
# ---------------------------------------------------------------------------

_NEW: list[str] = []


def _future_for(text: str) -> asyncio.Future:
    fut = _CACHE.get(text)
    if fut is not None and fut.done() and not fut.cancelled() and fut.result() is None:
        fut = None          # an earlier compile gave up (outage/quota): try again for this ruleset
    if fut is None:
        fut = asyncio.get_running_loop().create_future()
        _CACHE[text] = fut
        _NEW.append(text)
    return fut


def _flush_new() -> None:
    if not _NEW:
        return
    texts = list(dict.fromkeys(_NEW))
    _NEW.clear()
    for i in range(0, len(texts), BATCH):
        asyncio.create_task(_compile_texts(texts[i:i + BATCH]))


async def _compile_texts(texts: list[str]) -> None:
    started = time.monotonic()
    todo = list(texts)
    feedback = ""
    attempt = 0
    while todo and time.monotonic() - started < TOTAL_BUDGET_S:
        attempt += 1
        try:
            results, problems = await _call_and_build(todo, feedback)
        except Exception as e:   # network, quota, bad JSON ...
            log.warning("compile attempt %d failed (%s): %s", attempt, type(e).__name__, e)
            await asyncio.sleep(min(8.0, 0.5 * 2 ** (attempt - 1)))
            continue
        for text, rule in results.items():
            fut = _CACHE[text]
            if not fut.done():
                fut.set_result(rule)
        todo = [t for t in todo if t not in results]
        if problems and attempt == 1:
            feedback = "Your previous answer had problems: " + "; ".join(problems)
            # accept rules with only unknown-fact problems after one corrective retry
        elif problems:
            break
    for text in todo:
        fut = _CACHE[text]
        if not fut.done():
            log.error("giving up compiling rule text: %r", text[:120])
            fut.set_result(None)
    log.info("compiled %d texts in %.2fs (%d attempts, models %s)",
             len(texts), time.monotonic() - started, attempt, MODELS)


async def _call_and_build(texts: list[str], feedback: str) -> tuple[dict, list]:
    payload = {"rules": [{"k": i, "text": t} for i, t in enumerate(texts)]}
    user = json.dumps(payload, ensure_ascii=False)
    if feedback:
        user += "\n\n" + feedback
    raw = await _llm(user)
    data = _parse_json(raw)
    items = data.get("rules") if isinstance(data, dict) else data
    if not isinstance(items, list):
        raise ValueError("no rules array in model output")
    results: dict[str, CompiledRule] = {}
    problems: list[str] = []
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("k"), int):
            continue
        k = item["k"]
        if not 0 <= k < len(texts):
            continue
        text = texts[k]
        try:
            rule = build_rule(item, text)
        except ValueError as e:
            problems.append(f"rule k={k}: {e}")
            continue
        unknown = sorted(f for f in rule.reads
                         if f not in KNOWN_FACTS and not f.startswith("undefined."))
        if unknown and not feedback:
            problems.append(f"rule k={k}: fact names {unknown} are not keywords; use an exact keyword "
                            f"from the table or undefined.<name> if the table does not define it")
            continue
        results[text] = rule
    return results, problems


# ---------------------------------------------------------------------------
# LLM
# ---------------------------------------------------------------------------

_clients: dict = {}


def _keys() -> list[str]:
    return _csv("GEMINI_API_KEYS", "GEMINI_API_KEY", "GOOGLE_API_KEY")


def _get_client(key: Optional[str] = None):
    from google import genai
    from google.genai import types
    key = key or (_keys() or [None])[0]
    if key not in _clients:
        _clients[key] = genai.Client(
            api_key=key,
            http_options=types.HttpOptions(retry_options=types.HttpRetryOptions(attempts=1)),
        )
    return _clients[key]


def _config(model: str):
    from google.genai import types
    kw: dict[str, Any] = {
        "system_instruction": SYSTEM_PROMPT,
        "response_mime_type": "application/json",
        "max_output_tokens": 8192,
    }
    gen3 = not model.startswith("gemini-2")
    temp = TEMPERATURE if TEMPERATURE is not None else ("" if gen3 else "0")
    if temp != "":
        kw["temperature"] = float(temp)
    thinking = THINKING or ("low" if gen3 else ("128" if "pro" in model else "0"))
    if thinking.lstrip("-").isdigit():
        kw["thinking_config"] = types.ThinkingConfig(thinking_budget=int(thinking))
    else:
        kw["thinking_config"] = types.ThinkingConfig(thinking_level=thinking.upper())
    return types.GenerateContentConfig(**kw)


_COOL: dict[tuple, float] = {}      # (model, key) -> monotonic time it may be used again
_STRIKES: dict[tuple, int] = {}


def _routes() -> list[tuple[str, Optional[str]]]:
    """Best model first; keys rotate per call to spread quota; cooled-down routes last."""
    global _ROUND
    keys = _keys() or [None]
    _ROUND += 1
    rot = keys[_ROUND % len(keys):] + keys[:_ROUND % len(keys)]
    routes = [(m, k) for m in MODELS for k in rot]
    now = time.monotonic()
    ready = [r for r in routes if _COOL.get(r, 0) <= now]
    cooling = sorted((r for r in routes if _COOL.get(r, 0) > now), key=lambda r: _COOL[r])
    return ready + cooling


_KEY_REJECTED = ("PERMISSION_DENIED", "UNAUTHENTICATED", "API_KEY_INVALID", "API key not valid",
                 "API key expired", "free tier is not available")


def _penalise(route: tuple, err: Exception) -> None:
    msg = str(err)
    code = getattr(err, "code", None)
    if code in (401, 403) or any(s in msg for s in _KEY_REJECTED):
        wait = 3600.0                             # key rejected (no access / billing / invalid)
    elif code == 404 or "NOT_FOUND" in msg or "no longer available" in msg:
        wait = 6 * 3600.0                         # model not available for this key
    elif "429" in msg or "RESOURCE_EXHAUSTED" in msg:
        n = _STRIKES[route] = _STRIKES.get(route, 0) + 1
        wait = min(1800.0, 30.0 * 2 ** (n - 1))  # quota: back off harder each time
    else:
        wait = 5.0                                # 503 overload, timeout, bad output
    _COOL[route] = time.monotonic() + wait


async def _one(route: tuple, user: str) -> str:
    global _SEM
    if _SEM is None:
        _SEM = asyncio.Semaphore(int(os.environ.get("COMPILE_CONCURRENCY", "32")))
    model, key = route
    async with _SEM:
        t0 = time.monotonic()
        resp = await asyncio.wait_for(
            _get_client(key).aio.models.generate_content(model=model, contents=user,
                                                         config=_config(model)),
            timeout=CALL_TIMEOUT_S)
        text = resp.text or ""
        if not text.strip():
            raise ValueError("empty response")
        log.info("llm %s ok in %.2fs", model, time.monotonic() - t0)
        return text


async def _llm(user: str) -> str:
    """One compile call over the failover routes.

    Errors fail over to the next route at once; a call that is still running
    after HEDGE_S gets a parallel backup on the next route (first answer wins).
    """
    routes = _routes()
    tasks: dict[asyncio.Task, tuple] = {}
    nxt = 0
    last: Exception = RuntimeError("no route")
    deadline = time.monotonic() + LLM_DEADLINE_S

    def launch() -> None:
        nonlocal nxt
        if nxt < len(routes):
            r = routes[nxt]
            nxt += 1
            tasks[asyncio.create_task(_one(r, user))] = r

    launch()
    try:
        while tasks:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            done, _ = await asyncio.wait(list(tasks), timeout=min(HEDGE_S, remaining),
                                         return_when=asyncio.FIRST_COMPLETED)
            if not done:
                launch()                  # slow answer: hedge on the next route
                continue
            for t in done:
                route = tasks.pop(t)
                try:
                    text = t.result()
                except Exception as e:    # 503 / 429 / 404 / timeout / empty
                    last = e
                    _penalise(route, e)
                    log.warning("llm %s failed: %s", route[0], str(e)[:160])
                    launch()
                    continue
                _STRIKES.pop(route, None)
                return text
    finally:
        for t in tasks:
            t.cancel()
    raise last


def _parse_json(raw: str) -> Any:
    s = raw.strip()
    if s.startswith("```"):
        s = re.sub(r"^```[a-zA-Z]*\s*", "", s)
        s = re.sub(r"\s*```$", "", s)
    try:
        return json.loads(s)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", s, re.S)
        if not m:
            raise
        return json.loads(m.group(0))


# ---------------------------------------------------------------------------
# Validation / normalisation of one compiled rule
# ---------------------------------------------------------------------------

def _norm_value(op: str, v: Any) -> Any:
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    if op in ("gt", "gte", "lt", "lte"):
        if isinstance(v, bool) or not isinstance(v, int):
            raise ValueError(f"{op} needs an integer value, got {v!r}")
        return v
    if op in ("in", "not_in", "contains_any"):
        if not isinstance(v, list):
            raise ValueError(f"{op} needs an array value, got {v!r}")
        return [int(x) if isinstance(x, float) and x.is_integer() else x for x in v]
    if op == "is_missing":
        return None
    if isinstance(v, (list, dict)):
        raise ValueError(f"{op} needs a scalar value, got {v!r}")
    return v


def _norm_cond(node: Any, depth: int = 0) -> dict:
    if depth > 8 or not isinstance(node, dict):
        raise ValueError("condition must be an object (max depth 8)")
    if "all" in node or "any" in node:
        key = "all" if "all" in node else "any"
        kids = node[key]
        if not isinstance(kids, list):
            raise ValueError(f"{key} needs a list")
        return {key: [_norm_cond(c, depth + 1) for c in kids]}
    if "not" in node:
        return {"not": _norm_cond(node["not"], depth + 1)}
    fact, op = node.get("fact"), node.get("op")
    if not isinstance(fact, str) or op not in OPS:
        raise ValueError(f"bad leaf {node!r}")
    fact = ALIASES.get(fact, fact)
    return {"fact": fact, "op": op, "value": _norm_value(op, node.get("value"))}


_REASON_WORDS = [
    ("account takeover", "ACCOUNT_TAKEOVER"), ("mule activity", "MULE_ACTIVITY"),
    ("social engineering scam", "SOCIAL_ENGINEERING_SCAM"), ("card testing", "CARD_TESTING"),
    ("dormant reactivation", "DORMANT_REACTIVATION"), ("no fraud reason", "NONE"),
]


def parse_outcome(text: str) -> dict:
    """Deterministic reading of the fixed outcome words; None where unsure."""
    t = text.replace("’", "'").replace("‘", "'")
    t = re.sub(r'"[^"]*"', " ", t)
    t = re.sub(r"“[^”]*”", " ", t)
    low = t.lower()
    decs = {d for d, pat in (("APPROVE", r"\bapprov"), ("HOLD", r"\bhold"), ("DECLINE", r"\bdeclin"))
            if re.search(pat, low)}
    reasons = {code for phrase, code in _REASON_WORDS if phrase in low}
    stop_yes = bool(re.search(r"further rules", low))
    stop_no = bool(re.search(r"check(ing)? the rest", low))
    return {
        "decision": next(iter(decs)) if len(decs) == 1 else None,
        "reason": next(iter(reasons)) if len(reasons) == 1 else None,
        "freeze": bool(re.search(r"\bfreez", low)),
        "stop": True if stop_yes and not stop_no else False if stop_no and not stop_yes else None,
    }


def build_rule(item: dict, text: str) -> CompiledRule:
    then = item.get("then") if isinstance(item.get("then"), dict) else item
    when = _norm_cond(item.get("when"))
    decision = then.get("decision")
    reason = then.get("reason")
    freeze = bool(then.get("freeze", False))
    stop = item.get("stop", then.get("stop"))
    det = parse_outcome(text)
    if det["decision"] and det["decision"] != decision:
        log.warning("outcome override decision %s -> %s", decision, det["decision"])
        decision = det["decision"]
    if det["reason"] and det["reason"] != reason:
        log.warning("outcome override reason %s -> %s", reason, det["reason"])
        reason = det["reason"]
    if det["freeze"] != freeze:
        freeze = det["freeze"]
    if det["stop"] is not None:
        stop = det["stop"]
    if decision not in DECISIONS or reason not in REASONS or not isinstance(stop, bool):
        raise ValueError(f"bad outcome decision={decision!r} reason={reason!r} stop={stop!r}")
    if decision != "DECLINE":
        freeze = False
    return CompiledRule(when=when, decision=decision, reason=reason, freeze=freeze, stop=stop,
                        reads=collect_reads(when))
