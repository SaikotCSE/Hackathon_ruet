"""Decides what each viewer may see of a case. Every route that returns case data goes through here.

The rule: people see what they need to do their job, and nothing about anyone else's customer.
"""

import re
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from app.city.records import bank_of
from app.engine.tables import Case, CaseKind, Freeze, Step
from app.engine.timeline import StepKind, taka
from app.portal.access import Viewer
from app.portal.tables import Role

LIVE = ("STARTING", "ACTIVE", "UNDER_REVIEW")
PREFIX = {"BCB": "BC", "DOEL": "DW", "NEON": "NB", "OHB": "OH", "SKY": "SK"}
_ACCOUNT = re.compile(r"\b(BC|DW|NB|OH|SK)-(\d{4,})\b")
_HIDDEN = "Only the customer's own bank can read this."


class Place(StrEnum):
    """Where a viewer stands in one case."""

    CUSTOMERS_BANK = "customers_bank"
    MONEY_BANK = "money_bank"
    ASKED_BANK = "asked_bank"
    OPERATOR = "operator"

    @property
    def sees_a_part(self) -> bool:
        return self in (Place.MONEY_BANK, Place.ASKED_BANK)


_WHY = {
    Place.CUSTOMERS_BANK: "Your customer reported this, so you see the whole case. Account numbers at other banks are "
    "shortened, because those people are not your customers.",
    Place.MONEY_BANK: "Stolen money reached an account at your bank. You see that account, the freeze and the reasons "
    "for it. The victim's name and words stay with their bank, because you don't need them to check the freeze.",
    Place.ASKED_BANK: "Somebody asked about an account at your bank. You see what we checked on it and what we "
    "decided, so that you can warn its owner. Who asked, and their words, stay with their own bank.",
    Place.OPERATOR: "You run the service, so you see every step, failure and cost. Customers' names and words stay "
    "with their bank.",
}


def banks_with_money(case: Case, freezes: list[Freeze]) -> set[str]:
    """Banks that hold, or held, money that we judged to be stolen."""
    trail = (case.facts.get("trace") or {}).get("accounts", {})
    return {account["bank"] for account in trail.values()} | {freeze.bank for freeze in freezes}


def bank_asked_about(case: Case) -> str | None:
    """The bank of the account that a caller wanted to hear about, when it isn't their own account."""
    accounts = case.facts.get("accounts", []) if case.kind == CaseKind.ACCESS else []
    return bank_of(accounts[0]) if accounts else None


def why_visible(place: Place, case: Case) -> str:
    if place == Place.CUSTOMERS_BANK and bank_asked_about(case) not in (None, case.bank):
        return (
            "Your customer asked about an account at another bank. You see their words and our decision. What we "
            "checked on that account is shown only to its own bank."
        )
    return _WHY[place]


def place_of(viewer: Viewer, case: Case, freezes: list[Freeze]) -> Place | None:
    """None means that the viewer gets the same answer as for a case that doesn't exist."""
    if viewer.role == Role.ADMIN:
        return Place.OPERATOR
    if viewer.bank_id == case.bank:
        return Place.CUSTOMERS_BANK
    if viewer.bank_id in banks_with_money(case, freezes):
        return Place.MONEY_BANK
    if viewer.bank_id == bank_asked_about(case):
        return Place.ASKED_BANK
    return None


def eyes_of(viewer: Viewer, case: Case, place: Place) -> "Eyes":
    behind = payments_behind(case, viewer.bank_id) if place == Place.MONEY_BANK else frozenset()
    return Eyes(place, viewer.bank_id, behind, bank_asked_about(case))


def payments_behind(case: Case, bank: str | None) -> frozenset[str]:
    """The customer's own payments whose money later reached this bank."""
    hops = (case.facts.get("trace") or {}).get("hops", [])
    accounts = {hop["to"] for hop in hops if hop["to_bank"] == bank}
    for _ in hops:
        accounts |= {hop["from"] for hop in hops if hop["to"] in accounts}
    return frozenset(hop["ref"] for hop in hops if hop["to"] in accounts)


@dataclass(frozen=True)
class Eyes:
    """One viewer looking at one case."""

    place: Place
    bank: str | None
    # For a bank that holds the money: the reported payments whose money reached it.
    payments: frozenset[str] = frozenset()
    asked_bank: str | None = None

    def owns(self, bank: str | None) -> bool:
        return self.place == Place.OPERATOR or bank == self.bank

    def read(self, value: Any) -> Any:
        """Shorten other banks' account numbers in any text, list or dictionary."""
        if self.place == Place.OPERATOR:
            return value
        if isinstance(value, str):
            own = PREFIX.get(self.bank or "")
            return _ACCOUNT.sub(lambda m: m[0] if m[1] == own else f"{m[1]}-••{m[2][-2:]}", value)
        if isinstance(value, dict):
            return {key: self.read(item) for key, item in value.items()}
        if isinstance(value, (list, tuple)):
            return [self.read(item) for item in value]
        return value

    def step(self, step: Step) -> dict | None:
        """One timeline entry, or None when it isn't this viewer's business."""
        detail, evidence = step.detail, step.evidence
        if self.place.sees_a_part:
            about_us = step.about_bank == self.bank or step.kind == StepKind.CLOSED
            our_decision = self.place == Place.ASKED_BANK or not self.payments.isdisjoint(step.evidence)
            if step.private or not (about_us or (step.kind == StepKind.DECISION and our_decision)):
                return None
            if step.kind == StepKind.CLOSED:
                detail, evidence = "", []
        elif step.private and self.place != Place.CUSTOMERS_BANK:
            detail = _HIDDEN
        elif step.kind == StepKind.CHECK and self.asked_bank == step.about_bank and not self.owns(self.asked_bank):
            detail, evidence = "Only the bank of that account can read this.", []
        if step.kind == StepKind.LESSON and not self.owns(step.about_bank):
            detail = "The correction was written by another bank."
        return {
            "id": step.id,
            "at": step.at,
            "kind": step.kind,
            "title": self.read(step.title),
            "detail": self.read(detail),
            "evidence": self.read(evidence),
            "documents": step.documents,
            "unsure": self.read(step.unsure),
            "bank": step.about_bank,
        }

    def freezes(self, freezes: list[Freeze]) -> list[dict]:
        seen = [f for f in freezes if f.bank == self.bank] if self.place.sees_a_part else freezes
        return [
            {
                "freeze_id": freeze.freeze_id,
                "case_id": freeze.case_id,
                "bank": freeze.bank,
                "account_id": self.read(freeze.account_id),
                "amount": freeze.amount,
                "basis": freeze.basis,
                "kind": freeze.kind,
                "status": freeze.status,
                "evidence": self.read(freeze.evidence),
                "placed_at": freeze.placed_at,
                "ends_at": freeze.ends_at,
                "ended_at": freeze.ended_at,
                "earlier_shift": freeze.earlier_shift,
            }
            for freeze in seen
        ]

    def summary(self, case: Case, freezes: list[Freeze]) -> str:
        if self.place == Place.ASKED_BANK:
            return "Somebody asked for details of an account at your bank."
        if self.place != Place.MONEY_BANK:
            return self.read(case.summary)
        hops = (case.facts.get("trace") or {}).get("hops", [])
        arrived = sum(h["stolen"] for h in hops if h["to_bank"] == self.bank != h["from_bank"])
        frozen = sum(f.amount for f in freezes if f.bank == self.bank and f.status in LIVE)
        still_here = sum(a["remaining"] for a in _accounts_on_trail(case).values() if a["bank"] == self.bank)
        if not frozen and not still_here:
            return f"{taka(arrived)} of stolen money reached your bank and moved on again."
        return f"{taka(arrived)} of stolen money reached your bank. {taka(frozen)} is frozen."

    def urgent(self, case: Case, freezes: list[Freeze]) -> str | None:
        if self.place != Place.MONEY_BANK or case.urgent is None:
            return self.read(case.urgent)
        undecided = [
            f
            for f in freezes
            if f.bank == self.bank and f.status in LIVE and (f.kind == "TEMPORARY" or f.status == "UNDER_REVIEW")
        ]
        return "A freeze at your bank ends unless it is confirmed." if undecided else None

    def money_map(self, case: Case, freezes: list[Freeze]) -> dict | None:
        """Accounts and payments of the trail, in a form that the page can draw."""
        trace = case.facts.get("trace")
        if not trace:
            return None
        hops = trace["hops"]
        if self.place == Place.MONEY_BANK:
            hops = [hop for hop in hops if self.bank in (hop["from_bank"], hop["to_bank"])]
        drawing = _Drawing(self, _accounts_on_trail(case), freezes)
        lines = [
            {
                "ref": hop["ref"],
                "at": hop["at"],
                "from": drawing.node(hop["from"], hop["from_bank"]),
                "to": drawing.node(hop["to"], hop["to_bank"]),
                "amount": hop["amount"],
                "stolen": hop["stolen"],
            }
            for hop in hops
        ]
        whole = self.place != Place.MONEY_BANK
        return {
            "stolen": trace["stolen"] if whole else None,
            "cashed_out": trace["cashed_out"] if whole else None,
            "out_of_sight": trace["out_of_sight"] if whole else None,
            "accounts": list(drawing.nodes.values()),
            "payments": lines,
        }


@dataclass
class _Drawing:
    """Numbers the accounts, because two shortened account numbers can look the same."""

    eyes: Eyes
    trail: dict[str, dict]
    freezes: list[Freeze]
    nodes: dict[str, dict] = field(default_factory=dict)

    def node(self, account_id: str | None, bank: str | None) -> str:
        key = account_id or f"unknown at {bank}"
        if key not in self.nodes:
            facts = self.trail.get(key)
            open_book = self.eyes.place != Place.MONEY_BANK or self.eyes.owns(bank)
            live = [f for f in self.freezes if f.account_id == key and f.status in LIVE]
            self.nodes[key] = {
                "key": f"n{len(self.nodes) + 1}",
                "label": self._label(account_id),
                "bank": None if account_id == "CASH" else bank,
                "kind": _kind(account_id, facts),
                "arrived": facts["arrived"] if facts and open_book else None,
                "remaining": facts["remaining"] if facts and open_book else None,
                "frozen": sum(f.amount for f in live) if open_book else None,
                "temporary": any(f.kind == "TEMPORARY" for f in live),
                "nature": facts["nature"] if facts and open_book else None,
                "signs": self.eyes.read([s["text"] for s in facts["signs"]]) if facts and open_book else [],
            }
        return self.nodes[key]["key"]

    def _label(self, account_id: str | None) -> str:
        if account_id == "CASH":
            return "Taken out in cash"
        return self.eyes.read(account_id) if account_id else "An account we can't see"


def _kind(account_id: str | None, facts: dict | None) -> str:
    if account_id is None:
        return "unseen"
    if account_id == "CASH":
        return "cash"
    return "reached" if facts else "source"


def _accounts_on_trail(case: Case) -> dict[str, dict]:
    return (case.facts.get("trace") or {}).get("accounts", {})
