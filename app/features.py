"""Built-in facts and history features (Rule Language §1.5, §1.6 and §2).

Every feature is one row of a spec table, computed from the night's history
(valid, non-duplicate events already processed, in seq order).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any, Callable, Optional

from .keywords import MONEY_OUT


class _Missing:
    def __repr__(self) -> str:
        return "MISSING"


MISSING = _Missing()

OUT4 = ("TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY")


def is_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def get_path(ev: dict, path: str) -> Any:
    """Value at a dotted path of an event; MISSING if absent or null."""
    cur: Any = ev
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return MISSING
        cur = cur[part]
    return MISSING if cur is None else cur


# key name -> how to read it from an event
KEYS: dict[str, str] = {
    "account": "account_id",
    "customer": "customer.id",
    "card": "card_id",
    "device": "device_id",
    "payee": "counterparty.account_id",
}


@dataclass(frozen=True)
class F:
    kind: str                      # count | sum | max | distinct | latest | since
    types: tuple
    key: str                       # one of KEYS
    window: Optional[int] = None   # minutes; None = whole night
    incl: bool = False             # does the current event also count?
    filt: Optional[Callable[[dict], bool]] = None
    field: Optional[str] = None    # summed / maxed / distinct / latest field


def _failed(e: dict) -> bool:
    return e.get("success") is False


def _succeeded(e: dict) -> bool:
    return e.get("success") is True


def _big(e: dict) -> bool:
    return is_int(e.get("amount")) and e["amount"] >= 10000


def _small(e: dict) -> bool:
    return is_int(e.get("amount")) and e["amount"] <= 100


def _new_payee(e: dict) -> bool:
    return get_path(e, "counterparty.first_seen") is MISSING


FEATURES: dict[str, F] = {
    "f.agents_90m": F("distinct", ("MFS_CASHOUT",), "account", 90, incl=True, field="agent_id"),
    "f.bills_20m": F("count", ("BILL_PAY",), "account", 20),
    "f.card_30m": F("count", ("CARD_TXN",), "card", 30),
    "f.card_cnt_5m": F("count", ("CARD_TXN",), "card", 5),
    "f.card_count_10m": F("count", ("CARD_TXN",), "card", 10),
    "f.card_max_120m": F("max", ("CARD_TXN",), "card", 120, incl=True, field="amount"),
    "f.card_max_30m": F("max", ("CARD_TXN",), "card", 30, field="amount"),
    "f.card_txn_15m": F("count", ("CARD_TXN",), "card", 15),
    "f.cash_count_60m": F("count", ("MFS_CASHOUT",), "customer", 60),
    "f.cash_max_45m": F("max", ("MFS_CASHOUT",), "account", 45, field="amount"),
    "f.cashouts_10m": F("count", ("MFS_CASHOUT",), "account", 10),
    "f.cp_senders_30m": F("distinct", ("TRANSFER",), "payee", 30, incl=True, field="account_id"),
    "f.cust_amt_60m": F("sum", ("TRANSFER", "LOGIN"), "customer", 60, field="amount"),
    "f.dev_big_60m": F("count", ("TRANSFER", "MFS_CASHOUT"), "device", 60, filt=_big),
    "f.dev_fail_30m": F("count", ("LOGIN",), "device", 30, filt=_failed),
    "f.dev_people_60m": F("distinct", ("LOGIN", "TRANSFER"), "device", 60, field="customer.id"),
    "f.devices_60m": F("distinct", ("LOGIN",), "customer", 60, field="device_id"),
    "f.failed_25m": F("count", ("LOGIN",), "customer", 25, filt=_failed),
    "f.last_memo": F("latest", ("TRANSFER",), "account", field="memo"),
    "f.last_out_memo": F("latest", ("TRANSFER", "MFS_CASHOUT"), "account", field="memo"),
    "f.last_reset_method": F("latest", ("PASSWORD_RESET",), "customer", field="method"),
    "f.mins_since_device_change": F("since", ("DEVICE_CHANGE",), "customer"),
    "f.mins_since_fail": F("since", ("LOGIN",), "customer", filt=_failed),
    "f.mins_since_login": F("since", ("LOGIN",), "customer", filt=_succeeded),
    "f.mins_since_out": F("since", OUT4, "account"),
    "f.mins_since_reset": F("since", ("PASSWORD_RESET",), "customer"),
    "f.mins_since_sim_swap": F("since", ("SIM_SWAP",), "customer"),
    "f.new_device": F("latest", ("DEVICE_CHANGE",), "customer", field="new_device_id"),
    "f.out_cnt_60m": F("count", OUT4, "account", 60),
    "f.out_new_sum_90m": F("sum", ("TRANSFER",), "account", 90, filt=_new_payee, field="amount"),
    "f.out_sum_30m_inc": F("sum", OUT4, "account", 30, incl=True, field="amount"),
    "f.payers_60m": F("distinct", ("TRANSFER",), "payee", 60, field="account_id"),
    "f.senders_15m": F("distinct", ("TRANSFER",), "payee", 15, incl=True, field="account_id"),
    "f.senders_to_cp_60m": F("distinct", ("TRANSFER",), "payee", 60, incl=True, field="account_id"),
    "f.small_card_10m": F("count", ("CARD_TXN",), "card", 10, filt=_small),
    "f.tr_max_60m": F("max", ("TRANSFER",), "account", 60, field="amount"),
}
for _n in (20, 30, 45, 60):
    FEATURES[f"f.failed_logins_{_n}m"] = F("count", ("LOGIN",), "customer", _n, filt=_failed)
for _n in (10, 15, 20, 25, 30):
    FEATURES[f"f.out_count_{_n}m"] = F("count", OUT4, "account", _n)
for _n in (15, 30, 60, 90):
    FEATURES[f"f.out_sum_{_n}m"] = F("sum", OUT4, "account", _n, field="amount")


def _typed(v: Any) -> tuple:
    """Distinct-count identity: values of different JSON types differ."""
    return (type(v).__name__, v)


def compute_feature(name: str, cur: dict, history: list) -> Any:
    spec = FEATURES[name]
    key_path = KEYS[spec.key]
    k = get_path(cur, key_path)
    if k is MISSING:
        return MISSING
    t = cur["_t"]
    lo = t - spec.window * 60 if spec.window is not None else None

    def qualifies(e: dict) -> bool:
        if e["type"] not in spec.types:
            return False
        ek = get_path(e, key_path)
        if ek is MISSING or type(ek) is not type(k) or ek != k:
            return False
        return spec.filt is None or spec.filt(e)

    if spec.kind in ("since", "latest"):
        for e in reversed(history):
            if qualifies(e):
                if spec.kind == "since":
                    return (t - e["_t"]) // 60
                return get_path(e, spec.field)
        return MISSING

    pool = [e for e in history if (lo is None or e["_t"] >= lo) and e["_t"] <= t and qualifies(e)]
    if spec.incl and qualifies(cur):
        pool.append(cur)

    if spec.kind == "count":
        return len(pool)
    if spec.kind == "sum":
        return sum(e[spec.field] for e in pool if is_int(e.get(spec.field)))
    if spec.kind == "max":
        vals = [e[spec.field] for e in pool if is_int(e.get(spec.field))]
        return max(vals) if vals else MISSING
    if spec.kind == "distinct":
        vals = {_typed(v) for v in (get_path(e, spec.field) for e in pool) if v is not MISSING}
        return len(vals)
    raise ValueError(spec.kind)


def compute_builtin(name: str, cur: dict, sess: Any) -> Any:
    typ = cur["type"]
    if typ not in MONEY_OUT:
        return MISSING
    if name == "account.balance":
        acct = sess.accounts.get(cur["account_id"])
        return acct.available if acct is not None else MISSING
    if name == "txn.hour":
        return int(cur["ts"][11:13])
    if name == "txn.geo_is_home":
        geo = get_path(cur, "geo")
        home = get_path(cur, "customer.home_geo")
        if geo is MISSING or home is MISSING:
            return MISSING
        return geo == home
    if name == "txn.amount_pct_of_monthly_avg":
        avg = get_path(cur, "customer.avg_monthly_out")
        if not is_int(avg) or not is_int(cur.get("amount")):
            return MISSING
        return (cur["amount"] * 100) // max(1, avg)
    if typ != "TRANSFER":
        return MISSING
    cp = cur.get("counterparty") or {}
    first_seen = cp.get("first_seen")
    if name == "counterparty.is_new":
        return first_seen is None
    if name == "counterparty.first_seen_days":
        if first_seen is None:
            return MISSING
        return (date.fromisoformat(cur["ts"][:10]) - date.fromisoformat(first_seen)).days
    if name == "counterparty.confirmed_fraud":
        return cp.get("account_id") in sess.confirmed_fraud
    if name == "counterparty.mins_since_beneficiary_add":
        payee = cp.get("account_id")
        cust = get_path(cur, "customer.id")
        for e in reversed(sess.history):
            if (e["type"] == "BENEFICIARY_ADD"
                    and get_path(e, "customer.id") == cust
                    and get_path(e, "beneficiary.account_id") == payee):
                return (cur["_t"] - e["_t"]) // 60
        return MISSING
    return MISSING
