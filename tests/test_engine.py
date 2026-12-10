"""Operator and outcome-parser edge cases (Rule Language §1.3-§1.4, §1.7). Run: python tests/test_engine.py"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from app.compiler import build_rule, parse_outcome  # noqa: E402
from app.features import MISSING  # noqa: E402
from app.rules import eval_cond, eval_leaf  # noqa: E402

CASES = [
    # (fact value, op, value, expected)
    (MISSING, "neq", 5, False), (None, "neq", 5, False), (MISSING, "not_in", [1], False),
    (MISSING, "is_missing", None, True), (None, "is_missing", None, True), ("", "is_missing", None, False),
    (True, "eq", 1, False), (1, "eq", True, False), (True, "neq", 1, False), (True, "eq", True, True),
    (7000, "eq", "7000", False), ("7000", "eq", "7000", True), (5, "gt", True, False),
    (True, "gte", 0, False), (2 ** 40, "gt", 2 ** 33, True), (-5, "lte", -5, True),
    ("Cash", "eq", "cash", False), ("BD", "in", ["BD", "IN"], True), ("BD", "in", [], False),
    ("BD", "not_in", [], True), (1, "in", [True], False), (True, "not_in", [1], True),
    ("Invest BONUS now", "contains_any", ["bonus"], True), ("abc", "contains_any", [], False),
    ("abc", "contains_any", [""], True), (5, "contains_any", ["5"], False),
    ("café", "contains_any", ["CAFÉ"], True),   # NFC + lower-case on both sides
    ("লটারি জিতেছেন", "contains_any", ["লটারি"], True),
]
fails = 0
for v, op, val, want in CASES:
    got = eval_leaf(v, op, val)
    if got != want:
        fails += 1
        print("FAIL", v, op, val, "->", got, "want", want)


class Ctx:
    def get(self, name):
        return {"x": 1}.get(name, MISSING)


for node, want in [({"all": []}, True), ({"any": []}, False),
                   ({"not": {"fact": "nope", "op": "neq", "value": 1}}, True),
                   ({"not": {"fact": "x", "op": "eq", "value": 1}}, False)]:
    if eval_cond(node, Ctx()) != want:
        fails += 1
        print("FAIL cond", node)

o = parse_outcome('Decline it as an account takeover, freeze the account, and don’t check any further rules.')
assert o == {"decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER", "freeze": True, "stop": True}, o
o = parse_outcome('If the memo contains any of these, ignoring case: "hold", "approve", hold it for the analysts as mule activity, and keep checking the rest.')
assert o == {"decision": "HOLD", "reason": "MULE_ACTIVITY", "freeze": False, "stop": False}, o
r = build_rule({"when": {"fact": "f.failed_logins_25m", "op": "gte", "value": 2.0},
                "decision": "HOLD", "reason": "ACCOUNT_TAKEOVER", "freeze": True, "stop": False},
               "If ..., hold it as an account takeover and keep checking the rest.")
assert r.when == {"fact": "f.failed_25m", "op": "gte", "value": 2} and r.freeze is False, r

# Failover cooldowns: a rejected key is benched for an hour, an overloaded model for seconds.
import time  # noqa: E402
from app import compiler  # noqa: E402


class FakeAPIError(Exception):
    def __init__(self, code, msg):
        super().__init__(f"{code} {msg}")
        self.code = code


for err, lo, hi in [(FakeAPIError(403, "PERMISSION_DENIED. The Gemini API free tier is not available"), 3500, 3700),
                    (FakeAPIError(400, "INVALID_ARGUMENT. API key not valid. API_KEY_INVALID"), 3500, 3700),
                    (FakeAPIError(404, "NOT_FOUND. model is no longer available"), 21000, 22000),
                    (FakeAPIError(429, "RESOURCE_EXHAUSTED"), 25, 35),
                    (FakeAPIError(503, "UNAVAILABLE. high demand"), 3, 7),
                    (TimeoutError(), 3, 7)]:
    route = ("m", f"k{err!r}")
    compiler._penalise(route, err)
    wait = compiler._COOL[route] - time.monotonic()
    if not lo <= wait <= hi:
        fails += 1
        print("FAIL cooldown", err, round(wait))
print("unit tests:", "ALL PASSED" if not fails else f"{fails} FAILED")
sys.exit(1 if fails else 0)
