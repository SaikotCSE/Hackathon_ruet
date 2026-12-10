# Night Watch — Byte City AI Hackathon (RUET CSE Fest 2K27), Mission 01

A real-time fraud rule engine for the fictional Byte City Bank. One HTTP service
receives every event of many simulated banking nights, puts each night back in
order, keeps balances/holds/freezes exactly right, compiles the risk desk's
**spoken English rules** into executable rules with an LLM, and answers every
event synchronously.

- `GET /health` → `{"status":"ok"}`
- `POST /decide` → one event in, one decision out (Problem Statement §7–§8)

Live base URL: **https://hackathon-ruet.onrender.com** (`GET /` shows the deployed commit)

Checked against the live URL: the official Night 0 replay matches 7/7 deliveries, and the scenario suite
passes 52/52 checks, also with several nights running in parallel.

## How it works

```
POST /decide ─► validate.py ─► session.py (ordering) ─► engine.py (pipeline) ─► JSON
                 400 codes      dedupe / gap / stale      ledger + rules + facts
                                         ▲
             compiler.py (Gemini) ───────┘ compiled rules, cached by text
```

| Module | Responsibility |
|---|---|
| `app/validate.py` | Strict schema checks → `MALFORMED_JSON`, `MISSING_FIELD`, `INVALID_FIELD`, `UNKNOWN_TYPE`, `UNKNOWN_SESSION`, `UNKNOWN_ACCOUNT`. Invalid events change no state. |
| `app/session.py` | Per-night state. Events are applied strictly in `seq` order; an out-of-order event waits for the missing one up to `gap_timeout_ms`, then the gap is given up (a late copy gets `409 STALE_SEQ`). Duplicates (same `session_id`, `seq` and payload; only `received_at` may differ) replay the stored response; a different payload for a known seq gets `409 PAYLOAD_MISMATCH`. |
| `app/engine.py` | The decision pipeline of §10.2: money in → frozen → funds → rules → hold capacity (per Dhaka hour) → freeze → apply. Analyst verdicts release/capture holds and mark confirmed-fraud payees. |
| `app/rules.py` | Condition evaluator with the exact operator semantics of Rule Language §1.4 (missing/type mismatch → false, booleans are not numbers, NFC + lower-case `contains_any`), rule ordering, `facts` output. |
| `app/features.py` | All built-in facts and every `f.*` feature of the keyword table, each defined by one spec row (kind, event types, filter, key, window, includes-current). |
| `app/compiler.py`, `app/prompt.py` | Turns each English rule text into `{when, decision, reason, freeze, stop}` with Gemini (JSON mode), validates the result, and cross-checks the outcome with a deterministic parser of the fixed outcome words. |

### Design decisions
- **Compile once, reuse forever.** Rule texts are cached by exact text, so the same text always yields the same rule (deterministic answers, few LLM calls). Compilation starts the moment a ruleset arrives, even if it arrived out of order.
- **Official rules pre-loaded.** The compiled rules published by the organisers (Rule Language examples / Night 0) are loaded at startup from `app/official_rules.json`, so those texts are answered instantly without an LLM call.
- **Failed compiles are retried.** If a compile gives up (LLM outage or quota), the text is not cached as failed: the next ruleset containing it compiles it again.
- **Never 422.** The expected answer to a valid `SESSION_START`/`RULES_UPDATE` is always the ACK; a rule that cannot be compiled simply never matches instead of discarding the whole ruleset.
- **Bounded latency.** Every request is answered well inside the 8 s limit: gap waits are ≤ `gap_timeout_ms`, and rule evaluation waits for a pending compile at most ~6 s.
- **Multiple matching rules** (organisers' clarification, 10 Dec): the strictest decision wins (DECLINE > HOLD > APPROVE); `reason_codes` holds only the reasons of the matched rules whose decision is the winning one, in evaluation order (de-duplicated, `NONE` only when there is no other code, as the organisers clarified); `matched_rules` lists every matched rule. Implemented in one function (`rules.combine`).
- **Single process, in-memory state**, one async event loop; nights are fully isolated by `session_id`.

## Run locally

```bash
python3 -m venv .venv            # or: python3 -m venv --without-pip .venv
.venv/bin/pip install -r requirements.txt
echo 'GEMINI_API_KEYS=key1,key2' > .env  # git-ignored
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8765 --workers 1
```

Tests (against any base URL):

```bash
python tests/replay.py http://127.0.0.1:8765 tests/fixtures/night0.json   # Night 0, exact expected answers
python tests/scenarios.py http://127.0.0.1:8765                           # validation, idempotency, ledger, burst, isolation, features
python tests/compile_eval.py --model gemini-3.5-flash-lite --batch 1      # rule-compilation accuracy + latency
```

For offline engine tests without an LLM, start the server with
`NW_SEED_FILE=tests/fixtures/night0_seed.json,tests/fixtures/scenario_seed.json`
(pre-compiled rules for the test texts only).

## Deploy (Render)

`render.yaml` is a Render Blueprint with these settings; a manual web service works the same:

- Runtime Python, region Singapore, single instance
- Build: `pip install -r requirements.txt`
- Start: `uvicorn app.main:app --host 0.0.0.0 --port $PORT --workers 1` (one worker: all state is in memory)
- Health check path: `/health`
- Env: `GEMINI_API_KEYS` (comma-separated keys, rotated on quota errors). Optional: `GEMINI_MODELS`
  (comma-separated failover chain, default below), `GEMINI_THINKING`, `GEMINI_TEMPERATURE`.
- On Render the app pings its own `RENDER_EXTERNAL_URL` every 5 minutes so the free instance does not sleep.

### Rule compiler model
Default chain: `gemini-3.5-flash-lite` → `gemini-3.5-flash` → `gemini-3.6-flash` → `gemini-3.1-flash-lite` → `gemini-3.8-flash`.
Each rule text is compiled by its own call (calls run in parallel). If a call has not answered after 4 s,
a backup call goes to the next model/key and the first valid answer wins. A model/key pair that
returns 404, 429 or 503 is cooled down and tried last. On the 18-rule evaluation set in `tests/compile_eval.py`,
`gemini-3.5-flash-lite` compiled 18/18 rules correctly with a median of about 3 s per rule.

## Tech stack
Python 3.13/3.14, FastAPI, Uvicorn, Google Gen AI SDK (`google-genai`) with a Gemini model, python-dotenv, httpx. Hosted on Render.

## AI tools used
- **Claude Code** (Anthropic, model Claude Opus 5.5): AI coding assistant used to write and test this code during the event.
- **Google Gemini API** (`gemini-3.5-flash-lite`, with the failover chain above): used at runtime to translate the desk's English rule texts into the rule language.

## Credits
FastAPI (MIT), Uvicorn (BSD-3), Starlette (BSD-3), Pydantic (MIT), google-genai (Apache-2.0), python-dotenv (BSD-3), httpx (BSD-3). Problem statement, rule language and Night 0 fixture © RUET CSE Fest 2K27 organisers.
