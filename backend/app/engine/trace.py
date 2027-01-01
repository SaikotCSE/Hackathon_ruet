"""Follows stolen money from account to account. Pure functions: no network, no database.

The rule: once stolen money reaches an account, the next larger payments out of it count as the
stolen money moving on, up to the amount that arrived. Everyday payments under `SMALL_PAYMENT`
are taken to be the owner's own spending, so a grocery shop is never pulled into a theft.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime

CASH = "CASH"
SMALL_PAYMENT = 1_000


@dataclass(frozen=True)
class Payment:
    """One transfer. An account is None when a bank that isn't connected doesn't name it."""

    ref: str
    at: datetime
    amount: int
    source: str | None
    source_bank: str
    target: str | None
    target_bank: str
    memo: str = ""
    # Only from a bank that isn't connected: whether these two accounts had paid each other earlier.
    dealt_before: bool | None = None


@dataclass(frozen=True)
class Hop:
    """A payment that carried stolen money, and how much of it was stolen."""

    payment: Payment
    stolen: int
    depth: int


@dataclass
class Holding:
    """What one account received of the stolen money, and what became of it."""

    account: str
    bank: str
    depth: int
    arrived: int = 0
    moved_on: int = 0
    # Payments under SMALL_PAYMENT since the money arrived. They don't count as stolen money that moved on.
    small_spending: int = 0
    arrivals: list[Hop] = field(default_factory=list)

    @property
    def remaining(self) -> int:
        return self.arrived - self.moved_on


@dataclass
class Trace:
    hops: list[Hop]
    holdings: dict[str, Holding]
    cashed_out: int
    # Left a bank that doesn't show us where its customers' money goes.
    out_of_sight: int
    # Accounts that hold stolen money but whose payments we haven't looked up yet.
    unexplored: set[str]

    @property
    def stolen(self) -> int:
        return sum(hop.stolen for hop in self.hops if hop.depth == 0)


def follow(
    stolen: Iterable[Payment],
    payments_by_account: Mapping[str, Iterable[Payment]],
    *,
    stop_at: frozenset[str] = frozenset(),
    frozen: Mapping[str, list[tuple[datetime, int]]] | None = None,
) -> Trace:
    """Replay all payments in the order they happened.

    `stop_at` holds accounts where the trail ends, such as an honest shop or the victim's own account.
    `frozen` says how much was locked in an account and since when: locked money can't move on.
    """
    stolen = list(stolen)
    stolen_refs = {payment.ref for payment in stolen}
    later = {
        payment.ref: payment
        for account, payments in payments_by_account.items()
        for payment in payments
        if payment.source == account and payment.ref not in stolen_refs
    }
    trace = Trace(hops=[], holdings={}, cashed_out=0, out_of_sight=0, unexplored=set())
    for payment in sorted([*stolen, *later.values()], key=lambda p: (p.at, p.ref)):
        if payment.ref in stolen_refs:
            part, depth = payment.amount, 0
        else:
            source = trace.holdings.get(payment.source)
            if source is None or payment.source in stop_at:
                continue
            if payment.amount < SMALL_PAYMENT:
                source.small_spending += payment.amount
                continue
            part = min(payment.amount, source.remaining - _locked(frozen, payment))
            depth = source.depth + 1
            if part <= 0:
                continue
            source.moved_on += part
        hop = Hop(payment, part, depth)
        trace.hops.append(hop)
        if payment.target == CASH:
            trace.cashed_out += part
        elif payment.target is None:
            trace.out_of_sight += part
        else:
            holding = trace.holdings.setdefault(payment.target, Holding(payment.target, payment.target_bank, depth))
            holding.arrived += part
            holding.arrivals.append(hop)
    trace.unexplored = {
        account for account in trace.holdings if account not in payments_by_account and account not in stop_at
    }
    return trace


def _locked(frozen: Mapping[str, list[tuple[datetime, int]]] | None, payment: Payment) -> int:
    return sum(amount for since, amount in (frozen or {}).get(payment.source, []) if since <= payment.at)
