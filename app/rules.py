"""Rule evaluation (Rule Language §1.2-§1.4) and fact resolution."""
from __future__ import annotations

import unicodedata
from dataclasses import dataclass, field
from typing import Any, Optional

from .features import FEATURES, MISSING, compute_builtin, compute_feature, get_path, is_int
from .keywords import BUILTINS, EVENT_FIELDS

SEVERITY = {"APPROVE": 0, "HOLD": 1, "DECLINE": 2}
GRADED_FACTS = BUILTINS | set(FEATURES)   # names echoed in `facts`


@dataclass
class CompiledRule:
    when: dict
    decision: str
    reason: str
    freeze: bool
    stop: bool
    reads: set = field(default_factory=set)


class FactContext:
    """Resolves fact keywords for one event, memoised."""

    def __init__(self, sess: Any, ev: dict):
        self.sess = sess
        self.ev = ev
        self.cache: dict[str, Any] = {}

    def get(self, name: str) -> Any:
        if name in self.cache:
            return self.cache[name]
        if name in EVENT_FIELDS:
            v = get_path(self.ev, name[len("event."):])
        elif name in BUILTINS:
            v = compute_builtin(name, self.ev, self.sess)
        elif name in FEATURES:
            v = compute_feature(name, self.ev, self.sess.history)
        else:
            v = MISSING   # anything the keyword table does not define
        self.cache[name] = v
        return v


def _same_type(a: Any, b: Any) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool)
    if is_int(a) or is_int(b):
        return is_int(a) and is_int(b)
    return type(a) is type(b)


def _norm(s: str) -> str:
    return unicodedata.normalize("NFC", s).lower()


def eval_leaf(v: Any, op: str, value: Any) -> bool:
    if op == "is_missing":
        return v is MISSING or v is None
    if v is MISSING or v is None:
        return False
    if op in ("eq", "neq"):
        if not _same_type(v, value):
            return False
        return v == value if op == "eq" else v != value
    if op in ("gt", "gte", "lt", "lte"):
        if not is_int(v) or not is_int(value):
            return False
        return {"gt": v > value, "gte": v >= value, "lt": v < value, "lte": v <= value}[op]
    if op in ("in", "not_in"):
        if not isinstance(value, list):
            return False
        found = any(_same_type(v, x) and v == x for x in value)
        return found if op == "in" else not found
    if op == "contains_any":
        if not isinstance(v, str) or not isinstance(value, list):
            return False
        hay = _norm(v)
        return any(isinstance(x, str) and _norm(x) in hay for x in value)
    return False


def eval_cond(node: dict, ctx: FactContext) -> bool:
    if "all" in node:
        return all(eval_cond(c, ctx) for c in node["all"])
    if "any" in node:
        return any(eval_cond(c, ctx) for c in node["any"])
    if "not" in node:
        return not eval_cond(node["not"], ctx)
    return eval_leaf(ctx.get(node["fact"]), node["op"], node.get("value"))


def combine(matched: list, default: dict) -> tuple[str, list, bool]:
    """Final decision, reason codes and freeze flag from the matched rules.

    Organisers' clarification (10 Dec): the strictest matched decision wins
    (DECLINE > HOLD > APPROVE), and reason_codes holds only the reasons of the
    matched rules whose decision is that winning decision, in evaluation order
    (de-duplicated; NONE only when nothing else applies). matched_rules still
    lists every matched rule.
    """
    if not matched:
        return default.get("decision", "APPROVE"), [default.get("reason", "NONE")], False
    decision = max((r.decision for _, r in matched), key=lambda d: SEVERITY[d])
    codes: list = []
    for _, r in matched:
        if r.decision == decision and r.reason not in codes:
            codes.append(r.reason)
    codes = [c for c in codes if c != "NONE"] or ["NONE"]
    freeze = any(r.decision == "DECLINE" and r.freeze for _, r in matched)
    return decision, codes, freeze


def evaluate(entries: list, default: dict, ctx: FactContext) -> dict:
    """entries: [(rule_id, priority, CompiledRule|None)] of enabled rules."""
    ordered = sorted(entries, key=lambda e: (e[1], e[0]))
    facts: dict[str, Any] = {}
    for _, _, rule in ordered:
        if rule is None:
            continue
        for name in sorted(rule.reads):
            if name in GRADED_FACTS and name not in facts:
                v = ctx.get(name)
                facts[name] = None if v is MISSING else v
    matched = []
    for rid, _, rule in ordered:
        if rule is None:
            continue
        if eval_cond(rule.when, ctx):
            matched.append((rid, rule))
            if rule.stop:
                break
    decision, codes, freeze = combine(matched, default)
    return {"decision": decision, "reason_codes": codes,
            "matched_rules": [rid for rid, _ in matched], "freeze": freeze, "facts": facts}


def collect_reads(node: dict, out: Optional[set] = None) -> set:
    out = set() if out is None else out
    if "all" in node:
        for c in node["all"]:
            collect_reads(c, out)
    elif "any" in node:
        for c in node["any"]:
            collect_reads(c, out)
    elif "not" in node:
        collect_reads(node["not"], out)
    elif "fact" in node:
        out.add(node["fact"])
    return out
