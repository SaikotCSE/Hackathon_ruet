"""Request validation (Problem Statement §7 and §8.4).

validate() returns (event, canonical_payload) or raises Invalid(status, code).
Each invalid test event has exactly one problem, so a single pass suffices.
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime
from typing import Any

from .keywords import EVENT_TYPES, MONEY, MONEY_OUT


class Invalid(Exception):
    def __init__(self, code: str, status: int = 400):
        super().__init__(code)
        self.code = code
        self.status = status


TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+06:00$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

RAILS = {"NPSB", "BEFTN", "RTGS", "INTERNAL"}
ENTRY_MODES = {"ONLINE", "POS"}
VERDICTS = {"FRAUD", "LEGIT"}
SEGMENTS = {"STUDENT", "SALARIED", "BUSINESS", "ELDERLY", "EXPAT_FAMILY", "GENERAL"}
AGE_BANDS = {"18-25", "26-35", "36-45", "46-59", "60+"}

ENVELOPE = ("session_id", "seq", "type", "ts", "received_at")


def _is_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def parse_ts(v: Any) -> int:
    if not isinstance(v, str) or not TS_RE.match(v):
        raise Invalid("INVALID_FIELD")
    try:
        return int(datetime.fromisoformat(v).timestamp())
    except ValueError:
        raise Invalid("INVALID_FIELD")


# ---- field checkers: each gets the (present, non-null) value ----------------

def _str(v):
    if not isinstance(v, str):
        raise Invalid("INVALID_FIELD")


def _bool(v):
    if not isinstance(v, bool):
        raise Invalid("INVALID_FIELD")


def _pos_int(v):
    if not _is_int(v) or v <= 0:
        raise Invalid("INVALID_FIELD")


def _nonneg_int(v):
    if not _is_int(v) or v < 0:
        raise Invalid("INVALID_FIELD")


def _enum(values):
    def check(v):
        if not isinstance(v, str) or v not in values:
            raise Invalid("INVALID_FIELD")
    return check


def _ts(v):
    parse_ts(v)


def _obj(fields):
    """Nested block: every listed sub-field is required."""
    def check(v):
        if not isinstance(v, dict):
            raise Invalid("INVALID_FIELD")
        _check_fields(v, fields)
    return check


def _first_seen(v):
    if not isinstance(v, str) or not DATE_RE.match(v):
        raise Invalid("INVALID_FIELD")
    try:
        date.fromisoformat(v)
    except ValueError:
        raise Invalid("INVALID_FIELD")


def _accounts(v):
    if not isinstance(v, list):
        raise Invalid("INVALID_FIELD")
    for a in v:
        if not isinstance(a, dict):
            raise Invalid("INVALID_FIELD")
        _check_fields(a, [("account_id", _str), ("customer_id", _str), ("balance", _nonneg_int)])


def _ruleset(v):
    if not isinstance(v, dict):
        raise Invalid("INVALID_FIELD")


OPTIONAL = object()  # marker: field may be absent or null

CUSTOMER = ("customer", _obj([
    ("id", _str), ("segment", _enum(SEGMENTS)), ("age_band", _enum(AGE_BANDS)),
    ("account_age_days", _nonneg_int), ("last_active_days", _nonneg_int),
    ("avg_monthly_out", _nonneg_int), ("home_geo", _str),
]))
COUNTERPARTY = ("counterparty", _obj([
    ("account_id", _str), ("bank", _str), ("name", _str), ("first_seen", ("nullable", _first_seen)),
]))
MERCHANT = ("merchant", _obj([("id", _str), ("category", _str), ("country", _str)]))
BENEFICIARY = ("beneficiary", _obj([("account_id", _str), ("bank", _str), ("name", _str)]))
CONFIG = ("config", _obj([
    ("night_start", _ts), ("night_end", _ts), ("hold_capacity_per_hour", _nonneg_int),
    ("gap_timeout_ms", _nonneg_int), ("accounts", _accounts), ("rules", _ruleset),
]))
MEMO = ("memo", ("optional", _str))
ACCT = ("account_id", _str)
AMOUNT = ("amount", _pos_int)

SPEC: dict[str, list] = {
    "SESSION_START": [CONFIG],
    "RULES_UPDATE": [("rules", _ruleset)],
    "SESSION_END": [],
    "LOGIN": [CUSTOMER, ("device_id", _str), ("geo", _str), ("success", _bool)],
    "DEVICE_CHANGE": [CUSTOMER, ("old_device_id", _str), ("new_device_id", _str)],
    "SIM_SWAP": [CUSTOMER],
    "PASSWORD_RESET": [CUSTOMER, ("device_id", _str), ("method", _str)],
    "BENEFICIARY_ADD": [CUSTOMER, BENEFICIARY],
    "ANALYST_VERDICT": [("ref_seq", _pos_int), ("verdict", _enum(VERDICTS))],
    "TRANSFER": [CUSTOMER, ACCT, AMOUNT, ("rail", _enum(RAILS)), ("device_id", _str),
                 ("geo", _str), COUNTERPARTY, MEMO],
    "MFS_CASHOUT": [CUSTOMER, ACCT, AMOUNT, ("agent_id", _str), ("geo", _str), MEMO],
    "CARD_TXN": [CUSTOMER, ACCT, AMOUNT, ("card_id", _str), MERCHANT,
                 ("entry_mode", _enum(ENTRY_MODES))],
    "BILL_PAY": [CUSTOMER, ACCT, AMOUNT, ("biller_category", _str)],
    "SALARY_CREDIT": [CUSTOMER, ACCT, AMOUNT, ("source", _str)],
    "REMITTANCE_IN": [CUSTOMER, ACCT, AMOUNT, ("source_country", _str)],
}


def _check_fields(obj: dict, fields: list) -> None:
    for name, check in fields:
        mode = "required"
        if isinstance(check, tuple):
            mode, check = check
        if mode == "nullable":
            if name not in obj:
                raise Invalid("MISSING_FIELD")
            if obj[name] is None:
                continue
        elif mode == "optional":
            if obj.get(name) is None:
                continue
        elif obj.get(name) is None:
            raise Invalid("MISSING_FIELD")
        check(obj[name])


def parse_body(raw: bytes) -> dict:
    def _reject(_c):
        raise ValueError("non-finite number")
    try:
        obj = json.loads(raw.decode("utf-8"), parse_constant=_reject)
    except (ValueError, UnicodeDecodeError):
        raise Invalid("MALFORMED_JSON")
    if not isinstance(obj, dict):
        raise Invalid("MALFORMED_JSON")
    return obj


def canonical(ev: dict) -> str:
    """Identity of a delivery for duplicate detection: the whole payload except received_at
    (organisers' clarification: a duplicate has the same session_id, seq and payload; only
    received_at may differ). JSON text keeps true != 1 and 1 != 1.0."""
    return json.dumps({k: v for k, v in ev.items() if k != "received_at" and not k.startswith("_")},
                      sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def validate(raw: bytes, sessions: dict) -> tuple[dict, str]:
    ev = parse_body(raw)
    for f in ENVELOPE:
        if ev.get(f) is None:
            raise Invalid("MISSING_FIELD")
    typ = ev["type"]
    if not isinstance(typ, str):
        raise Invalid("INVALID_FIELD")
    if typ not in EVENT_TYPES:
        raise Invalid("UNKNOWN_TYPE")
    if not isinstance(ev["session_id"], str):
        raise Invalid("INVALID_FIELD")
    _pos_int(ev["seq"])
    t = parse_ts(ev["ts"])
    if parse_ts(ev["received_at"]) < t:
        raise Invalid("INVALID_FIELD")
    _check_fields(ev, SPEC[typ])

    if typ != "SESSION_START":
        sess = sessions.get(ev["session_id"])
        if sess is None:
            raise Invalid("UNKNOWN_SESSION")
        if typ in MONEY:
            if ev["account_id"] not in sess.accounts:
                raise Invalid("UNKNOWN_ACCOUNT")
            if typ == "TRANSFER" and ev["rail"] == "INTERNAL" \
                    and ev["counterparty"]["account_id"] not in sess.accounts:
                raise Invalid("UNKNOWN_ACCOUNT")

    canon = canonical(ev)
    ev["_t"] = t
    return ev, canon


__all__ = ["Invalid", "validate", "canonical", "MONEY_OUT"]
