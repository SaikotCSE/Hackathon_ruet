"""Finds the reported payments in the bank's records, also when the caller names none or only some."""

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from itertools import combinations

from app.engine.reading import TRANSFER_ID, find_ids, largest_amount
from app.engine.signs import earlier_dealings
from app.engine.timeline import counted, taka
from app.engine.trace import CASH, SMALL_PAYMENT, Payment

_RECENT = timedelta(hours=48)
_SAME_INCIDENT = timedelta(minutes=60)
_MAX_TOGETHER = 5


@dataclass
class Found:
    """The reported payments, and how we know that they are the right ones."""

    payments: list[Payment] = field(default_factory=list)
    how: str = ""
    unsure: str | None = None


def claimed_ids(texts: Iterable[str], named: Iterable[str | None]) -> list[str]:
    ids = [ref for ref in named if ref]
    for text in texts:
        ids += find_ids(TRANSFER_ID, text)
    return list(dict.fromkeys(ids))


def claimed_total(readings: Iterable[dict], answers: Iterable[str], files: Iterable[dict] = ()) -> int | None:
    """What the callers say was taken in all. A later message or answer can raise it, as people remember more.

    A receipt often shows one payment of several, so its amount counts only when the callers name none.
    """
    told = [*(said.get("amount_total") for said in readings), *(largest_amount(text) for text in answers)]
    printed = [amount for said in files for amount in said["amounts"]]
    return max((amount for amount in told if amount), default=None) or max(printed, default=None)


def match_payments(
    named: list[Payment],
    own_payments: Iterable[Payment],
    own_accounts: set[str],
    *,
    reported_at: datetime,
    total: int | None,
    count: int | None,
) -> Found:
    """Combine what the caller named with other payments of the same incident on their own account."""
    own_payments = list(own_payments)
    strangers = [
        payment
        for payment in own_payments
        if payment.source in own_accounts
        and payment.target not in own_accounts | {CASH}
        and payment.amount >= SMALL_PAYMENT
        and reported_at - _RECENT <= payment.at <= reported_at
        and payment.ref not in {p.ref for p in named}
        and not payment.dealt_before
        and not (payment.target and earlier_dealings(own_payments, payment.source, payment.target, payment.at))
    ]
    if named:
        return _add_unnamed(named, strangers, total, count)
    return _search(strangers, own_payments, own_accounts, reported_at, total)


def is_another_loss(
    total: int,
    known: list[Payment],
    own_payments: Iterable[Payment],
    own_accounts: set[str],
    *,
    first_reported_at: datetime,
    reported_at: datetime,
) -> bool:
    """Whether someone who writes again and names only a sum means other payments than the `known` ones.

    A sum that also fits the first loss is the first loss, unless the money left only after they had reported that.
    """
    own_payments = list(own_payments)

    def matching(named: list[Payment]) -> Found:
        return match_payments(named, own_payments, own_accounts, reported_at=reported_at, total=total, count=None)

    found = matching([]).payments
    if not known or not found or {p.ref for p in known} & {p.ref for p in found}:
        return False
    if all(payment.at > first_reported_at for payment in found):
        return True
    return total not in {payment.amount for payment in known} and matching(known).unsure is not None


def _add_unnamed(named: list[Payment], strangers: list[Payment], total: int | None, count: int | None) -> Found:
    found = Found(list(named), "The caller named the payment, and it is in the bank's records.")
    known = sum(payment.amount for payment in named)
    close = sorted(
        (p for p in strangers if min(abs(p.at - n.at) for n in named) <= _SAME_INCIDENT),
        key=lambda p: min(abs(p.at - n.at) for n in named),
    )[:8]
    more: tuple[Payment, ...] = ()
    if total and total > known:
        more = _adding_up_to(close, total - known)
    if not more and count and count > len(named):
        more = tuple(close[: count - len(named)])
    if more:
        found.payments = sorted([*named, *more], key=lambda p: p.at)
        together = taka(known + sum(p.amount for p in more))
        found.how = (
            f"The caller named {counted(len(named), 'payment')}. We found {len(more)} more on the same account "
            f"within the hour, to people they had never paid before. Together they make {together}."
        )
    elif total and total != known:
        found.unsure = f"The caller said {taka(total)}, but the records show {taka(known)}. We follow the records."
    return found


def _search(
    strangers: list[Payment],
    own_payments: list[Payment],
    own_accounts: set[str],
    reported_at: datetime,
    total: int | None,
) -> Found:
    """Nothing was named: look for the claimed amount, first among payments to strangers."""
    if total is None:
        if len(strangers) == 1:
            return Found(strangers, "It is the only recent payment to someone the caller had never paid before.")
        return Found()
    together = _adding_up_to(sorted(strangers, key=lambda p: p.at, reverse=True)[:8], total)
    if together:
        return Found(
            sorted(together, key=lambda p: p.at),
            f"The caller gave no payment id. We found {taka(total)} leaving their account to someone they had never "
            "paid before.",
        )
    exact = [
        payment
        for payment in own_payments
        if payment.source in own_accounts
        and payment.target != CASH
        and payment.amount == total
        and reported_at - _RECENT <= payment.at <= reported_at
    ]
    return Found(exact[-1:], "The caller gave no payment id. The amount matches one payment.") if exact else Found()


def _adding_up_to(candidates: list[Payment], total: int) -> tuple[Payment, ...]:
    for size in range(1, min(_MAX_TOGETHER, len(candidates)) + 1):
        for group in combinations(candidates, size):
            in_one_incident = max(p.at for p in group) - min(p.at for p in group) <= _SAME_INCIDENT
            if in_one_incident and sum(payment.amount for payment in group) == total:
                return group
    return ()
