"""Applies one in-order event to its night (Problem Statement §10)."""
from __future__ import annotations

import logging
from typing import Any

from . import compiler
from .keywords import MONEY_IN, MONEY_OUT
from .rules import FactContext, evaluate
from .session import ACK, Hold, Session

log = logging.getLogger("nightwatch.engine")


def _ack() -> dict:
    return {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}


def _fmt(v: Any) -> str:
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "true" if v else "false"
    return str(v)


async def process(sess: Session, ev: dict) -> tuple[int, dict]:
    typ = ev["type"]
    try:
        if typ == "SESSION_START":
            sess.ruleset = compiler.start(ev["config"]["rules"])
            return 200, _ack()
        if typ == "RULES_UPDATE":
            sess.ruleset = compiler.start(ev["rules"])
            return 200, _ack()
        if typ == "ANALYST_VERDICT":
            _verdict(sess, ev)
            return 200, _ack()
        if typ in MONEY_IN:
            acct = sess.accounts[ev["account_id"]]
            acct.available += ev["amount"]
            return 200, {
                "decision": "APPROVE", "reason_codes": ["NONE"], "matched_rules": [],
                "actions": [], "balance_after": acct.available, "facts": {},
                "explanation": f"APPROVE: credit of {ev['amount']} to {ev['account_id']}.",
            }
        if typ in MONEY_OUT:
            return 200, await _money_out(sess, ev)
        return 200, _ack()
    finally:
        sess.events[ev["seq"]] = ev
        sess.history.append(ev)


def _verdict(sess: Session, ev: dict) -> None:
    ref = ev["ref_seq"]
    hold = sess.holds.get(ref)
    if hold is not None and hold.open:
        hold.open = False
        if ev["verdict"] == "FRAUD":
            sess.accounts[hold.account_id].available += hold.amount      # released
        elif hold.internal_to is not None:
            sess.accounts[hold.internal_to].available += hold.amount     # captured
    target = sess.events.get(ref)
    if ev["verdict"] == "FRAUD" and target is not None and target["type"] == "TRANSFER":
        sess.confirmed_fraud.add(target["counterparty"]["account_id"])


async def _money_out(sess: Session, ev: dict) -> dict:
    acct_id = ev["account_id"]
    acct = sess.accounts[acct_id]
    amount = ev["amount"]

    if acct.frozen:
        return _system_decline(acct, "ACCOUNT_FROZEN", f"account {acct_id} is frozen")
    if acct.available < amount:
        return _system_decline(acct, "INSUFFICIENT_FUNDS",
                               f"available {acct.available} is lower than {amount}")

    rs = sess.ruleset
    if rs is not None:
        await rs.wait(sess.compile_deadline())
        entries, default = rs.entries(), rs.default
    else:
        entries, default = [], {"decision": "APPROVE", "reason": "NONE"}
    result = evaluate(entries, default, FactContext(sess, ev))
    decision, codes, matched = result["decision"], result["reason_codes"], result["matched_rules"]

    if decision == "HOLD":
        bucket = ev["ts"][:13]          # Dhaka date + hour
        if sess.hold_count[bucket] >= sess.capacity:
            decision, codes = "APPROVE", ["HOLD_CAPACITY_EXCEEDED"]
        else:
            sess.hold_count[bucket] += 1

    actions = []
    if decision == "DECLINE" and result["freeze"]:
        actions = [{"type": "FREEZE", "account_id": acct_id}]
        acct.frozen = True

    internal_to = None
    if ev["type"] == "TRANSFER" and ev["rail"] == "INTERNAL":
        internal_to = ev["counterparty"]["account_id"]
    if decision == "APPROVE":
        acct.available -= amount
        if internal_to is not None:
            sess.accounts[internal_to].available += amount
    elif decision == "HOLD":
        acct.available -= amount
        sess.holds[ev["seq"]] = Hold(acct_id, amount, internal_to)

    by = ", ".join(matched) if matched else "default"
    facts_txt = ", ".join(f"{k}={_fmt(v)}" for k, v in result["facts"].items())
    explanation = f"{decision} by {by} ({', '.join(codes)})" + (f"; facts: {facts_txt}." if facts_txt else ".")
    return {
        "decision": decision, "reason_codes": codes, "matched_rules": matched,
        "actions": actions, "balance_after": acct.available, "facts": result["facts"],
        "explanation": explanation,
    }


def _system_decline(acct, code: str, why: str) -> dict:
    return {
        "decision": "DECLINE", "reason_codes": [code], "matched_rules": [], "actions": [],
        "balance_after": acct.available, "facts": {}, "explanation": f"DECLINE: {why}.",
    }


__all__ = ["process", "ACK"]
