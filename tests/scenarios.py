"""Synthetic nights with hand-computed expectations.

Usage: python tests/scenarios.py BASE_URL [--write-seed PATH] [--skip-probe]

Rule texts are written the way the desk speaks; locally they are pre-seeded
(--write-seed), against a deployed service they go through the real compiler.
"""
from __future__ import annotations

import asyncio
import json
import random
import sys
import time
import uuid

import httpx

DAY = "2026-12-10"
NEXT = "2026-12-11"
CUST = {"segment": "SALARIED", "age_band": "26-35", "account_age_days": 900,
        "last_active_days": 1, "avg_monthly_out": 20000, "home_geo": "Rajshahi"}

R1 = ("Decline it as mule activity and freeze the account if the amount is 90000 Taka or more, "
      "and don't check any further rules.")
R2 = ("If the amount is at least 20000 Taka, hold it for the analysts as an account takeover "
      "and keep checking the rest.")
R4 = ("Decline it as mule activity when the bank's analysts have confirmed the payee as a fraudster, "
      "and keep checking the rest.")
PROBE_FACTS = [
    "f.out_count_10m", "f.out_sum_30m_inc", "f.mins_since_login", "f.mins_since_fail",
    "f.failed_25m", "f.failed_logins_45m", "txn.hour", "txn.amount_pct_of_monthly_avg",
    "txn.geo_is_home", "counterparty.is_new", "counterparty.first_seen_days",
    "counterparty.mins_since_beneficiary_add", "f.last_memo", "f.last_out_memo",
    "f.dev_people_60m", "f.payers_60m", "f.senders_to_cp_60m", "f.out_new_sum_90m",
    "f.last_reset_method", "f.mins_since_reset", "f.devices_60m", "f.card_30m",
    "f.dev_big_60m", "account.balance", "f.cust_amt_60m", "f.agents_90m", "f.mins_since_out",
    "f.tr_max_60m", "f.small_card_10m", "f.cashouts_10m", "f.cash_count_60m",
    "f.mins_since_sim_swap", "f.new_device", "counterparty.confirmed_fraud", "f.card_max_120m",
]
PROBE_TEXT = "PROBE (local test only): approve it with no fraud reason and keep checking the rest."

SEED = [
    {"text": R1, "rule": {"when": {"fact": "event.amount", "op": "gte", "value": 90000},
                          "then": {"decision": "DECLINE", "reason": "MULE_ACTIVITY", "freeze": True},
                          "stop": True}},
    {"text": R2, "rule": {"when": {"fact": "event.amount", "op": "gte", "value": 20000},
                          "then": {"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER", "freeze": False},
                          "stop": False}},
    {"text": R4, "rule": {"when": {"fact": "counterparty.confirmed_fraud", "op": "eq", "value": True},
                          "then": {"decision": "DECLINE", "reason": "MULE_ACTIVITY", "freeze": False},
                          "stop": False}},
    {"text": PROBE_TEXT, "rule": {"when": {"any": [{"fact": f, "op": "eq", "value": "__probe__"}
                                                   for f in PROBE_FACTS]},
                                  "then": {"decision": "APPROVE", "reason": "NONE", "freeze": False},
                                  "stop": False}},
]


def ts(hm: str, day: str = DAY) -> str:
    return f"{day}T{hm}:00+06:00"


class Night:
    def __init__(self, accounts: dict, rules: list, capacity: int = 5):
        self.sid = f"T-{uuid.uuid4().hex[:8]}"
        self.accounts = accounts
        self.start = {"session_id": self.sid, "seq": 1, "type": "SESSION_START",
                      "ts": ts("22:30"), "received_at": ts("22:30"),
                      "config": {"night_start": ts("22:30"), "night_end": ts("04:00", NEXT),
                                 "hold_capacity_per_hour": capacity, "gap_timeout_ms": 1500,
                                 "accounts": [{"account_id": a, "customer_id": "C" + a[1:],
                                               "balance": b} for a, b in accounts.items()],
                                 "rules": {"version": "T-1",
                                           "default": {"decision": "APPROVE", "reason": "NONE"},
                                           "rules": [{"id": rid, "priority": p, "enabled": True,
                                                      "text": t} for rid, p, t in rules]}}}

    def ev(self, seq: int, typ: str, when: str, day: str = DAY, **fields) -> dict:
        e = {"session_id": self.sid, "seq": seq, "type": typ, "ts": ts(when, day),
             "received_at": ts(when, day)}
        e.update(fields)
        return e

    def cust(self, acct: str, **over) -> dict:
        c = dict(CUST, id="C" + acct[1:])
        c.update(over)
        return c

    def transfer(self, seq, when, acct, amount, payee="X-9", rail="NPSB", first_seen=None,
                 device="D-1", geo="Dhaka", memo=None, day=DAY):
        return self.ev(seq, "TRANSFER", when, day, customer=self.cust(acct), account_id=acct,
                       amount=amount, rail=rail, device_id=device, geo=geo, memo=memo,
                       counterparty={"account_id": payee, "bank": "Other Bank", "name": "Payee",
                                     "first_seen": first_seen})

    def credit(self, seq, when, acct, amount, typ="SALARY_CREDIT", day=DAY):
        extra = {"source": "ACME"} if typ == "SALARY_CREDIT" else {"source_country": "AE"}
        return self.ev(seq, typ, when, day, customer=self.cust(acct), account_id=acct,
                       amount=amount, **extra)

    def verdict(self, seq, when, ref, verdict, day=DAY):
        return self.ev(seq, "ANALYST_VERDICT", when, day, ref_seq=ref, verdict=verdict)

    def end(self, seq, when="03:00", day=NEXT):
        return self.ev(seq, "SESSION_END", when, day)


FAILS: list[str] = []


def check(name: str, status: int, body: dict, exp_status: int = 200, **exp) -> None:
    problems = []
    if status != exp_status:
        problems.append(f"status {status} != {exp_status}")
    for k, v in exp.items():
        key = k.replace("__", ".")
        if k == "facts_subset":
            for fk, fv in v.items():
                got = (body.get("facts") or {}).get(fk, "<absent>")
                if got != fv or type(got) is not type(fv):
                    problems.append(f"facts[{fk}] {got!r} != {fv!r}")
        elif body.get(key) != v:
            problems.append(f"{key} {body.get(key)!r} != {v!r}")
    print(("OK   " if not problems else "FAIL ") + name + ("" if not problems else "  " + "; ".join(problems)))
    if problems:
        FAILS.append(name)


async def post(c: httpx.AsyncClient, base: str, payload) -> tuple[int, dict]:
    data = payload if isinstance(payload, (bytes, str)) else json.dumps(payload, ensure_ascii=False)
    r = await c.post(base + "/decide", content=data)
    try:
        return r.status_code, r.json()
    except Exception:
        return r.status_code, {"_raw": r.text}


async def s_validation(c, base):
    n = Night({"A-1": 10000}, [])
    check("start", *await post(c, base, n.start), decision="ACK")
    check("malformed json", *await post(c, base, b"{bad json"), 400, error="MALFORMED_JSON")
    check("array body", *await post(c, base, b"[1,2]"), 400, error="MALFORMED_JSON")
    e = n.transfer(2, "23:00", "A-1", 100); del e["session_id"]
    check("missing session_id", *await post(c, base, e), 400, error="MISSING_FIELD")
    e = n.transfer(2, "23:00", "A-1", 100); e["type"] = "WIRE"
    check("unknown type", *await post(c, base, e), 400, error="UNKNOWN_TYPE")
    e = n.transfer(2, "23:00", "A-1", 100); e["session_id"] = "NOPE-" + n.sid
    check("unknown session", *await post(c, base, e), 400, error="UNKNOWN_SESSION")
    for label, val in (("string", "100"), ("zero", 0), ("float", 12.5), ("negative", -5), ("bool", True)):
        e = n.transfer(2, "23:00", "A-1", 100); e["amount"] = val
        check(f"amount {label}", *await post(c, base, e), 400, error="INVALID_FIELD")
    e = n.transfer(2, "23:00", "A-1", 100, rail="SWIFT")
    check("bad rail", *await post(c, base, e), 400, error="INVALID_FIELD")
    e = n.transfer(2, "23:00", "A-1", 100); e["ts"] = "2026-12-10 23:00"
    check("bad ts", *await post(c, base, e), 400, error="INVALID_FIELD")
    e = n.transfer(2, "23:00", "A-1", 100); del e["counterparty"]["first_seen"]
    check("first_seen key missing", *await post(c, base, e), 400, error="MISSING_FIELD")
    e = n.transfer(2, "23:00", "A-1", 100); e["customer"]["segment"] = None
    check("customer.segment null", *await post(c, base, e), 400, error="MISSING_FIELD")
    check("unknown account", *await post(c, base, n.transfer(2, "23:00", "A-404", 100)), 400,
          error="UNKNOWN_ACCOUNT")
    check("internal to unknown", *await post(c, base, n.transfer(2, "23:00", "A-1", 100, payee="A-404",
                                                                 rail="INTERNAL")), 400,
          error="UNKNOWN_ACCOUNT")
    # the seq was never consumed by the invalid deliveries
    check("valid after invalids", *await post(c, base, n.transfer(2, "23:00", "A-1", 100)),
          decision="APPROVE", balance_after=9900)
    check("end", *await post(c, base, n.end(3)), decision="ACK")


async def s_idempotency(c, base):
    n = Night({"A-1": 10000}, [])
    check("dup start #1", *await post(c, base, n.start), decision="ACK")
    check("dup start #2", *await post(c, base, n.start), decision="ACK")
    e2 = n.transfer(2, "23:00", "A-1", 1000)
    s, b = await post(c, base, e2)
    check("seq2", s, b, decision="APPROVE", balance_after=9000)
    s2, b2 = await post(c, base, dict(e2, received_at=ts("23:05")))
    check("seq2 duplicate identical", s2, b2, **{k: b[k] for k in ("decision", "reason_codes",
                                                                    "matched_rules", "actions",
                                                                    "balance_after")})
    check("seq2 mismatch", *await post(c, base, n.transfer(2, "23:00", "A-1", 2000)), 409,
          error="PAYLOAD_MISMATCH")
    t0 = time.monotonic()
    s, b = await post(c, base, n.transfer(4, "23:10", "A-1", 1000))   # seq 3 dropped
    waited = time.monotonic() - t0
    check(f"seq4 after gap ({waited:.2f}s)", s, b, decision="APPROVE", balance_after=8000)
    if not 1.3 <= waited <= 3.0:
        FAILS.append("gap wait out of range")
        print(f"FAIL gap wait {waited:.2f}s")
    check("late seq3 stale", *await post(c, base, n.transfer(3, "23:05", "A-1", 1000)), 409,
          error="STALE_SEQ")
    check("invalid seq5", *await post(c, base, n.transfer(5, "23:20", "A-1", -5)), 400,
          error="INVALID_FIELD")
    check("valid seq5", *await post(c, base, n.transfer(5, "23:20", "A-1", 500)),
          decision="APPROVE", balance_after=7500)
    check("end", *await post(c, base, n.end(6)), decision="ACK")


async def s_ledger(c, base):
    n = Night({"A-1": 100000, "A-2": 50000},
              [("R1", 10, R1), ("R2", 20, R2), ("R4", 40, R4)], capacity=1)
    check("L start", *await post(c, base, n.start), decision="ACK")
    check("L2 hold", *await post(c, base, n.transfer(2, "23:00", "A-1", 25000, payee="X-9")),
          decision="HOLD", reason_codes=["ACCOUNT_TAKEOVER"], matched_rules=["R2"], actions=[],
          balance_after=75000, facts_subset={"counterparty.confirmed_fraud": False})
    check("L3 capacity", *await post(c, base, n.transfer(3, "23:10", "A-1", 30000, payee="X-5")),
          decision="APPROVE", reason_codes=["HOLD_CAPACITY_EXCEEDED"], matched_rules=["R2"],
          balance_after=45000)
    check("L4 fraud verdict", *await post(c, base, n.verdict(4, "23:20", 2, "FRAUD")), decision="ACK")
    check("L5 confirmed payee", *await post(c, base, n.transfer(5, "23:25", "A-1", 1000, payee="X-9")),
          decision="DECLINE", reason_codes=["MULE_ACTIVITY"], matched_rules=["R4"], actions=[],
          balance_after=70000, facts_subset={"counterparty.confirmed_fraud": True})
    check("L6 insufficient", *await post(c, base, n.transfer(6, "23:30", "A-1", 95000, payee="X-5")),
          decision="DECLINE", reason_codes=["INSUFFICIENT_FUNDS"], matched_rules=[], balance_after=70000)
    check("L7 salary", *await post(c, base, n.credit(7, "23:35", "A-1", 50000)),
          decision="APPROVE", reason_codes=["NONE"], balance_after=120000)
    check("L8 freeze", *await post(c, base, n.transfer(8, "23:40", "A-1", 95000, payee="X-5")),
          decision="DECLINE", reason_codes=["MULE_ACTIVITY"], matched_rules=["R1"],
          actions=[{"type": "FREEZE", "account_id": "A-1"}], balance_after=120000)
    check("L9 frozen", *await post(c, base, n.transfer(9, "23:45", "A-1", 100, payee="X-5")),
          decision="DECLINE", reason_codes=["ACCOUNT_FROZEN"], matched_rules=[], balance_after=120000)
    check("L10 remittance into frozen", *await post(c, base, n.credit(10, "23:50", "A-1", 5000,
                                                                      "REMITTANCE_IN")),
          decision="APPROVE", balance_after=125000)
    check("L11 internal hold", *await post(c, base, n.transfer(11, "00:05", "A-2", 20000, payee="A-1",
                                                               rail="INTERNAL", day=NEXT)),
          decision="HOLD", balance_after=30000)
    check("L12 legit verdict", *await post(c, base, n.verdict(12, "00:10", 11, "LEGIT", day=NEXT)),
          decision="ACK")
    check("L13 receiver credited", *await post(c, base, n.credit(13, "00:15", "A-1", 1, day=NEXT)),
          balance_after=145001)
    check("L14 capacity new hour", *await post(c, base, n.transfer(14, "00:20", "A-2", 25000,
                                                                   payee="X-7", day=NEXT)),
          decision="APPROVE", reason_codes=["HOLD_CAPACITY_EXCEEDED"], balance_after=5000)
    check("L15 combine HOLD+DECLINE", *await post(c, base, n.transfer(15, "00:25", "A-2", 2000,
                                                                      payee="X-9", day=NEXT)),
          decision="DECLINE", reason_codes=["MULE_ACTIVITY"], matched_rules=["R4"], balance_after=5000)
    check("L end", *await post(c, base, n.end(16)), decision="ACK")


async def s_burst(c, base):
    n = Night({"A-1": 100000}, [])
    check("B start", *await post(c, base, n.start), decision="ACK")
    events = [n.transfer(k, f"23:{k:02d}", "A-1", 5000) for k in range(2, 32)]
    order = list(events)
    random.shuffle(order)
    results = await asyncio.gather(*[post(c, base, e) for e in order])
    got = {e["seq"]: r for e, r in zip(order, results)}
    bad = []
    for k in range(2, 32):
        s, b = got[k]
        if k <= 21:
            ok = s == 200 and b.get("decision") == "APPROVE" and b.get("balance_after") == 100000 - 5000 * (k - 1)
        else:
            ok = s == 200 and b.get("reason_codes") == ["INSUFFICIENT_FUNDS"] and b.get("balance_after") == 0
        if not ok:
            bad.append(k)
    print(("OK   " if not bad else "FAIL ") + f"burst of 30 concurrent debits {bad if bad else ''}")
    if bad:
        FAILS.append("burst")
    check("B end", *await post(c, base, n.end(32)), decision="ACK")


async def s_isolation(c, base):
    x = Night({"A-1": 1000}, [])
    y = Night({"A-1": 5000}, [])
    await asyncio.gather(post(c, base, x.start), post(c, base, y.start))
    rx, ry = await asyncio.gather(post(c, base, x.transfer(2, "23:00", "A-1", 800)),
                                  post(c, base, y.transfer(2, "23:00", "A-1", 800)))
    check("iso X1", *rx, balance_after=200)
    check("iso Y1", *ry, balance_after=4200)
    rx, ry = await asyncio.gather(post(c, base, x.transfer(3, "23:05", "A-1", 800)),
                                  post(c, base, y.transfer(3, "23:05", "A-1", 800)))
    check("iso X2", *rx, reason_codes=["INSUFFICIENT_FUNDS"], balance_after=200)
    check("iso Y2", *ry, decision="APPROVE", balance_after=3400)


async def s_probe(c, base):
    n = Night({"A-1": 100000, "A-2": 100000}, [("PROBE", 10, PROBE_TEXT)])
    check("P start", *await post(c, base, n.start), decision="ACK")
    steps = [
        n.ev(2, "LOGIN", "22:40", customer=n.cust("A-1"), device_id="D-1", geo="Dhaka", success=False),
        n.ev(3, "LOGIN", "22:50", customer=n.cust("A-1"), device_id="D-2", geo="Dhaka", success=True),
        n.ev(4, "PASSWORD_RESET", "22:55", customer=n.cust("A-1"), device_id="D-2", method="SMS_OTP"),
        n.ev(5, "BENEFICIARY_ADD", "23:00", customer=n.cust("A-1"),
             beneficiary={"account_id": "X-1", "bank": "B", "name": "N"}),
        n.transfer(6, "23:05", "A-1", 10000, payee="X-1", device="D-2", memo="rent"),
        n.ev(7, "MFS_CASHOUT", "23:08", customer=n.cust("A-1"), account_id="A-1", amount=2000,
             agent_id="AG-1", geo="Rajshahi"),
        n.ev(8, "CARD_TXN", "23:09", customer=n.cust("A-1"), account_id="A-1", amount=50, card_id="K-1",
             merchant={"id": "M-1", "category": "GROCERY", "country": "BD"}, entry_mode="ONLINE"),
        n.transfer(9, "23:10", "A-2", 3000, payee="X-1", device="D-2", first_seen="2026-12-01"),
    ]
    for e in steps:
        s, b = await post(c, base, e)
        if s != 200:
            check(f"P seq{e['seq']}", s, b)
    s, b = await post(c, base, n.transfer(10, "23:15", "A-1", 4000, payee="X-1", device="D-2"))
    check("probe transfer facts", s, b, decision="APPROVE", facts_subset={
        "f.out_count_10m": 3, "f.out_sum_30m_inc": 16050, "f.mins_since_login": 25,
        "f.mins_since_fail": 35, "f.failed_25m": 0, "f.failed_logins_45m": 1, "txn.hour": 23,
        "txn.amount_pct_of_monthly_avg": 20, "txn.geo_is_home": False, "counterparty.is_new": True,
        "counterparty.first_seen_days": None, "counterparty.mins_since_beneficiary_add": 15,
        "f.last_memo": "rent", "f.last_out_memo": None, "f.dev_people_60m": 2, "f.payers_60m": 2,
        "f.senders_to_cp_60m": 2, "f.out_new_sum_90m": 10000, "f.last_reset_method": "SMS_OTP",
        "f.mins_since_reset": 20, "f.devices_60m": 2, "f.card_30m": None, "f.dev_big_60m": 1,
        "account.balance": 87950, "f.cust_amt_60m": 10000, "f.agents_90m": 1, "f.mins_since_out": 6,
        "f.tr_max_60m": 10000, "f.small_card_10m": None, "f.cashouts_10m": 1, "f.cash_count_60m": 1,
        "f.mins_since_sim_swap": None, "f.new_device": None, "counterparty.confirmed_fraud": False,
        "f.card_max_120m": None})
    s, b = await post(c, base, n.ev(11, "CARD_TXN", "23:16", customer=n.cust("A-1"), account_id="A-1",
                                     amount=60, card_id="K-1",
                                     merchant={"id": "M-1", "category": "GROCERY", "country": "BD"},
                                     entry_mode="ONLINE"))
    check("probe card facts", s, b, facts_subset={
        "f.card_30m": 1, "f.small_card_10m": 1, "f.card_max_120m": 60, "txn.geo_is_home": None,
        "counterparty.is_new": None, "f.dev_people_60m": None, "f.out_count_10m": 3,
        "account.balance": 83950})


async def main() -> int:
    args = sys.argv[1:]
    if "--write-seed" in args:
        path = args[args.index("--write-seed") + 1]
        json.dump(SEED, open(path, "w"), indent=1, ensure_ascii=False)
        print("seed written to", path)
        return 0
    base = args[0].rstrip("/")
    async with httpx.AsyncClient(timeout=20) as c:
        await s_validation(c, base)
        await s_idempotency(c, base)
        await s_ledger(c, base)
        await s_burst(c, base)
        await s_isolation(c, base)
        if "--skip-probe" not in args:
            await s_probe(c, base)
    print(f"\n{'ALL PASSED' if not FAILS else 'FAILED: ' + ', '.join(FAILS)}")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
