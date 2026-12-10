"""Measure rule-compilation accuracy and latency for a Gemini model.

Usage: python tests/compile_eval.py [--model NAME] [--thinking N|LEVEL] [--temperature T] [--list]
Needs GEMINI_API_KEY (read from .env).
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import statistics
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from dotenv import load_dotenv  # noqa: E402

load_dotenv()

L = lambda f, op, v=None: {"fact": f, "op": op, "value": v}  # noqa: E731
ALL = lambda *c: {"all": list(c)}  # noqa: E731
ANY = lambda *c: {"any": list(c)}  # noqa: E731
NOT = lambda c: {"not": c}  # noqa: E731

ATO02 = (ALL(L("f.mins_since_sim_swap", "lte", 60), L("counterparty.is_new", "eq", True),
             ANY(L("event.amount", "gte", 50000), L("f.out_count_10m", "gte", 1))),
         "DECLINE", "ACCOUNT_TAKEOVER", True, True)

CASES = [
    ("If the customer's SIM was swapped 60 minutes ago or less, and it's a transfer to a payee they have never paid before, and on top of both of those either the amount is 50000 Taka or more or the account has already sent 1 or more outgoing payments (transfers, MFS cash-outs, card payments or bill payments) in the 10 minutes before this one, then decline it as an account takeover, freeze the account, and don't check any further rules.", ATO02),
    ("Decline it as an account takeover and freeze the account when three things come together: the customer's latest SIM swap was 60 minutes ago or less, it's a transfer to a payee this customer has never paid before, and either the amount is at least 50000 Taka or this account already made at least 1 outgoing payment (a transfer, MFS cash-out, card payment or bill payment) in the 10 minutes before this one. Once that matches, don't check any further rules.", ATO02),
    ("If the customer has failed to log in 2 or more times in the 45 minutes before this event, and their SIM was swapped 60 minutes ago or less, hold it for the analysts as an account takeover, and keep checking the rest.",
     (ALL(L("f.failed_logins_45m", "gte", 2), L("f.mins_since_sim_swap", "lte", 60)), "HOLD", "ACCOUNT_TAKEOVER", False, False)),
    ("Hold it for the analysts as a dormant reactivation, and keep checking the rest, when the customer was last active 180 days or more before tonight and the amount, as a percentage of the customer's average monthly outgoing amount, is more than 300.",
     (ALL(L("event.customer.last_active_days", "gte", 180), L("txn.amount_pct_of_monthly_avg", "gt", 300)), "HOLD", "DORMANT_REACTIVATION", False, False)),
    ("Decline it as card testing and freeze the account, and don't check any further rules, if the same card has made 3 or more card payments of 100 Taka or less in the 10 minutes before this one and this card payment is made online.",
     (ALL(L("f.small_card_10m", "gte", 3), L("event.entry_mode", "eq", "ONLINE")), "DECLINE", "CARD_TESTING", True, True)),
    ("Hold it as mule activity and keep checking the rest when either 4 or more different sending accounts have transferred to the same payee account in the 15 minutes up to and including this one, or the payee has been confirmed as a fraudster by the bank's analysts.",
     (ANY(L("f.senders_15m", "gte", 4), L("counterparty.confirmed_fraud", "eq", True)), "HOLD", "MULE_ACTIVITY", False, False)),
    ("Decline it as a social engineering scam when all of these are true: the customer is elderly, it's a transfer to a payee they have never paid before, and the memo contains any of these, ignoring case: \"prize\", \"লটারি\", \"customs fee\". Don't check any further rules.",
     (ALL(L("event.customer.segment", "eq", "ELDERLY"), L("counterparty.is_new", "eq", True), L("event.memo", "contains_any", ["prize", "লটারি", "customs fee"])), "DECLINE", "SOCIAL_ENGINEERING_SCAM", False, True)),
    ("Approve it with no fraud reason and don't check any further rules when the customer's usual city is \"Dhaka\" and it is not the case that either the event was made away from the customer's usual city or the customer first paid this payee less than 30 days ago.",
     (ALL(L("event.customer.home_geo", "eq", "Dhaka"), NOT(ANY(L("txn.geo_is_home", "eq", False), L("counterparty.first_seen_days", "lt", 30)))), "APPROVE", "NONE", False, True)),
    ("Hold it for the analysts as an account takeover, and keep checking the rest, if either the device risk score is more than 70 or the memo is missing or null.",
     (ANY(L("undefined.x", "gt", 70), L("event.memo", "is_missing")), "HOLD", "ACCOUNT_TAKEOVER", False, False)),
    ("Decline it as an account takeover if the customer has failed to log in 3 or more times in the 50 minutes before this event, and keep checking the rest.",
     (L("undefined.x", "gte", 3), "DECLINE", "ACCOUNT_TAKEOVER", False, False)),
    ("Hold it as an account takeover when the customer failed to log in at least 2 times in the 25 minutes before this event and the method of the customer's latest password reset was \"CALL_CENTER\", then keep checking the rest.",
     (ALL(L("f.failed_25m", "gte", 2), L("f.last_reset_method", "eq", "CALL_CENTER")), "HOLD", "ACCOUNT_TAKEOVER", False, False)),
    ("Decline it as mule activity when the account has made 5 or more outgoing payments (transfers, MFS cash-outs, card payments or bill payments) in the 60 minutes before this one, and don't check any further rules.",
     (L("f.out_cnt_60m", "gte", 5), "DECLINE", "MULE_ACTIVITY", False, True)),
    ("Hold it as mule activity, and keep checking the rest, if the total amount of outgoing payments (transfers, MFS cash-outs, card payments or bill payments) from the same account in the 30 minutes up to and including this one is 100000 Taka or more.",
     (L("f.out_sum_30m_inc", "gte", 100000), "HOLD", "MULE_ACTIVITY", False, False)),
    ("Decline it as an account takeover when whether the login succeeded equals the string \"false\", and keep checking the rest.",
     (L("event.success", "eq", "false"), "DECLINE", "ACCOUNT_TAKEOVER", False, False)),
    ("Approve it with no fraud reason and keep checking the rest when the merchant's category is one of an empty list of values, which is never true.",
     (L("event.merchant.category", "in", []), "APPROVE", "NONE", False, False)),
    ("Hold it as a social engineering scam and keep checking the rest when the customer is aged 60 or more and the merchant's country is none of these: \"BD\".",
     (ALL(L("event.customer.age_band", "eq", "60+"), L("event.merchant.country", "not_in", ["BD"])), "HOLD", "SOCIAL_ENGINEERING_SCAM", False, False)),
    ("Decline it as mule activity and freeze the account, and don't check any further rules, when the account's MFS cash-outs in the 90 minutes up to and including this one went through 3 or more different agents and the largest earlier MFS cash-out from the same account in the 45 minutes before this one is at least 20000 Taka.",
     (ALL(L("f.agents_90m", "gte", 3), L("f.cash_max_45m", "gte", 20000)), "DECLINE", "MULE_ACTIVITY", True, True)),
    ("Hold it for the analysts as an account takeover, and keep checking the rest, when both the customer changed device 30 minutes ago or less and the customer added this payee as a beneficiary less than 10 minutes ago.",
     (ALL(L("f.mins_since_device_change", "lte", 30), L("counterparty.mins_since_beneficiary_add", "lt", 10)), "HOLD", "ACCOUNT_TAKEOVER", False, False)),
]


def canon(node):
    """Order-insensitive canonical form; all undefined.* names compare equal."""
    if "all" in node or "any" in node:
        k = "all" if "all" in node else "any"
        kids = [canon(c) for c in node[k]]
        if len(kids) == 1:
            return kids[0]
        return {k: sorted(kids, key=lambda x: json.dumps(x, sort_keys=True))}
    if "not" in node:
        return {"not": canon(node["not"])}
    fact = "undefined.x" if node["fact"].startswith("undefined.") else node["fact"]
    return {"fact": fact, "op": node["op"], "value": None if node["op"] == "is_missing" else node.get("value")}


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model")
    ap.add_argument("--thinking", default=None)
    ap.add_argument("--temperature", default=None)
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--batch", type=int, default=3)
    a = ap.parse_args()
    if a.model:
        os.environ["GEMINI_MODEL"] = a.model
    if a.thinking is not None:
        os.environ["GEMINI_THINKING"] = a.thinking
    if a.temperature is not None:
        os.environ["GEMINI_TEMPERATURE"] = a.temperature
    from app import compiler
    if a.list:
        for m in compiler._get_client().models.list():
            if "gemini" in m.name:
                print(m.name)
        return
    texts = [t for t, _ in CASES]
    batches = [texts[i:i + a.batch] for i in range(0, len(texts), a.batch)]
    t0 = time.monotonic()

    async def run(batch):
        err = ""
        for attempt in range(3):
            s = time.monotonic()
            try:
                res, problems = await compiler._call_and_build(batch, "")
                return batch, res, problems, time.monotonic() - s
            except Exception as e:
                err = f"{type(e).__name__}: {str(e)[:100]}"
                await asyncio.sleep(1.0)
        return batch, {}, [err], time.monotonic() - s

    out = await asyncio.gather(*[run(b) for b in batches])
    total = time.monotonic() - t0
    results, lat = {}, []
    for batch, res, problems, dt in out:
        lat.append(dt)
        results.update(res)
        for p in problems:
            print("PROBLEM:", p)
    ok = 0
    for text, (when, dec, rea, frz, stp) in CASES:
        r = results.get(text)
        if r is None:
            print("MISSING :", text[:90])
            continue
        good = (canon(r.when) == canon(when) and r.decision == dec and r.reason == rea
                and r.freeze == frz and r.stop == stp)
        ok += good
        if not good:
            print("WRONG   :", text[:90])
            print("   got :", json.dumps(r.when, ensure_ascii=False), r.decision, r.reason, r.freeze, r.stop)
            print("   want:", json.dumps(when, ensure_ascii=False), dec, rea, frz, stp)
    print(f"\nmodel={compiler.MODEL} thinking={compiler.THINKING!r} temp={compiler.TEMPERATURE!r}: "
          f"{ok}/{len(CASES)} correct; batch latency max {max(lat):.2f}s median "
          f"{statistics.median(lat):.2f}s; wall {total:.2f}s")


if __name__ == "__main__":
    asyncio.run(main())
