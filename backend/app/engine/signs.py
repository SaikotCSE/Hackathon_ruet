"""What an account's own records say about it. Pure functions: no network, no LLM.

One sign proves nothing (City Notice 3), so every sign is kept with its evidence, and a strong
sign is one that an ordinary customer's account would rarely show.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

from app.city.records import AccountRecord
from app.engine.timeline import counted, taka
from app.engine.trace import CASH, SMALL_PAYMENT, Payment
from app.rules.model import ActivityRange

_TONIGHT = timedelta(hours=24)
_QUICKLY = timedelta(minutes=60)
_MOST = 0.7  # of the money that arrived
_SHOP_TYPES = {"BUSINESS", "AGENT"}


class Weight(StrEnum):
    STRONG = "strong"
    WEAK = "weak"
    FOR_THE_ACCOUNT = "for_the_account"


class Nature(StrEnum):
    SUSPICIOUS = "suspicious"
    ORDINARY = "ordinary"
    UNCLEAR = "unclear"


@dataclass(frozen=True)
class Sign:
    code: str
    weight: Weight
    text: str
    evidence: tuple[str, ...] = ()


@dataclass(frozen=True)
class AccountCheck:
    account_id: str
    bank: str
    nature: Nature
    signs: tuple[Sign, ...]

    @property
    def warnings(self) -> tuple[Sign, ...]:
        return tuple(sign for sign in self.signs if sign.weight != Weight.FOR_THE_ACCOUNT)


def check_account(
    account: AccountRecord,
    payments: Iterable[Payment],
    arrivals: Iterable[Payment],
    *,
    also_named_in: int = 0,
    phones_in_trail: Mapping[str, str] | None = None,
    usual: ActivityRange | None = None,
    season: ActivityRange | None = None,
    paid_on: Iterable[Payment] = (),
) -> AccountCheck:
    """Judge an account that received reported money.

    `also_named_in` counts other cases tonight whose stolen money reached this account.
    `phones_in_trail` maps the other accounts in the trail to their phone numbers.
    `usual` is what the bank's manual calls usual for this type of account.
    `season` is a higher range for a time of the year, and `paid_on` the payments that it is meant for.
    """
    payments, arrivals = list(payments), sorted(arrivals, key=lambda p: p.at)
    first = arrivals[0].at
    signs = [
        *_size_signs(account, arrivals, usual),
        *_passing_through(account, payments, arrivals),
        *_strangers(account, payments, arrivals),
        *_silence(account, arrivals),
        *_identity_signs(account, first, phones_in_trail or {}),
    ]
    if also_named_in:
        text = f"Money from {counted(also_named_in, 'other reported theft')} tonight also reached this account."
        signs.append(Sign("named_before", Weight.STRONG, text, (account.id,)))
    business, fee = _ordinary_business(account, payments, arrivals), _seasonal(arrivals, season, list(paid_on))
    if business:
        signs = [sign for sign in signs if sign.code not in ("strangers", "passes_on")] + [business]
    if fee:
        signs = [sign for sign in signs if sign.code not in ("large_for_account", "passes_on")] + [fee]
    return AccountCheck(account.id, account.bank, _nature(signs, bool(business or fee)), tuple(signs))


def _nature(signs: list[Sign], ordinary: bool) -> Nature:
    strong = sum(sign.weight == Weight.STRONG for sign in signs)
    weak = sum(sign.weight == Weight.WEAK for sign in signs)
    if strong or weak >= 2:
        return Nature.SUSPICIOUS
    return Nature.ORDINARY if ordinary else Nature.UNCLEAR


def usual_month(account: AccountRecord, before: str) -> int:
    """The average received in the earlier months that we can see. `before` is a month such as 2027-01."""
    past = [month.received for month in account.months if month.month < before]
    return sum(past) // len(past) if past else 0


def _size_signs(account: AccountRecord, arrivals: list[Payment], manual: ActivityRange | None) -> list[Sign]:
    """The account's own past counts more than the bank's table, which every manual calls a guide and no proof."""
    usual = usual_month(account, f"{arrivals[0].at:%Y-%m}")
    total = sum(payment.amount for payment in arrivals)
    if total <= usual:
        return []
    weight = Weight.STRONG
    if usual:
        text = (
            f"{taka(total)} arrived at once, more than the account usually receives in a whole month ({taka(usual)})."
        )
    else:
        text = f"{taka(total)} arrived, and the account has no earlier activity to compare it with."
        if manual and total <= manual.monthly_received:
            weight = Weight.WEAK
            text += f" Up to {taka(manual.monthly_received)} a month is usual for an account of this type."
    return [Sign("large_for_account", weight, text, (account.id, *(p.ref for p in arrivals)))]


def _seasonal(arrivals: list[Payment], season: ActivityRange | None, paid_on: list[Payment]) -> Sign | None:
    """Such as semester fees: students receive more in some months, if the money goes on to a university."""
    arrived, passed = (sum(payment.amount for payment in payments) for payments in (arrivals, paid_on))
    if season is None or arrived > season.monthly_received or passed < _MOST * arrived:
        return None
    text = (
        f"{taka(passed)} went on to a {' or '.join(season.paid_on_to[:2])}. The bank calls up to "
        f"{taka(season.monthly_received)} a month usual for that until {season.until:%d %B %Y}."
    )
    return Sign("seasonal", Weight.FOR_THE_ACCOUNT, text, tuple(payment.ref for payment in paid_on))


def _passing_through(account: AccountRecord, payments: list[Payment], arrivals: list[Payment]) -> list[Sign]:
    arrived = sum(payment.amount for payment in arrivals)
    left = [
        payment
        for payment in payments
        if payment.source == account.id
        and payment.amount >= SMALL_PAYMENT
        and arrivals[0].at <= payment.at <= arrivals[-1].at + _QUICKLY
    ]
    total = sum(payment.amount for payment in left)
    if total < _MOST * arrived:
        return []
    minutes = int((left[0].at - arrivals[0].at).total_seconds() // 60)
    how = "in cash" if all(payment.target == CASH for payment in left) else "to other accounts"
    text = f"The money began to leave {how} {minutes} minutes after it arrived."
    return [Sign("passes_on", Weight.STRONG, text, tuple(payment.ref for payment in left))]


def _strangers(account: AccountRecord, payments: list[Payment], arrivals: list[Payment]) -> list[Sign]:
    """First-time payers tonight. The payer we already know about counts as one."""
    tonight = arrivals[0].at - _TONIGHT
    earlier = {payment.source for payment in payments if payment.at < tonight}
    new = {
        payment.source: payment.ref
        for payment in payments
        if payment.target == account.id
        and payment.at >= tonight
        and payment.amount >= SMALL_PAYMENT
        and payment.source not in earlier | {CASH, None}
    }
    if not account.is_visible:
        new = _hidden_strangers(account, payments, {p.ref: p.source for p in arrivals}, tonight)
    if len(new) < 2:
        return []
    text = f"{len(new)} people who had never paid this account before sent it money tonight."
    return [Sign("strangers", Weight.STRONG, text, tuple(new.values()))]


def _hidden_strangers(
    account: AccountRecord, payments: list[Payment], payers: Mapping[str, str | None], tonight: datetime
) -> dict[str | None, str]:
    """First-time payers at a bank that isn't connected. It hides who paid, and says only whether the two had dealt
    before. `payers` names those that we know from the other side, so several payments of one victim count once."""
    return {
        payers.get(payment.ref, payment.ref): payment.ref
        for payment in payments
        if payment.target == account.id
        and payment.at >= tonight
        and payment.amount >= SMALL_PAYMENT
        and payment.dealt_before is False
    }


def _silence(account: AccountRecord, arrivals: list[Payment]) -> list[Sign]:
    """An account that goes quiet for two months and then receives a large sum."""
    this_month = f"{arrivals[0].at:%Y-%m}"
    received = {month.month: month.received for month in account.months if month.month < this_month}
    if not received:
        return []
    busiest = max(received.values())
    year, month = arrivals[0].at.year, arrivals[0].at.month
    last_three = [f"{year + (month - back - 1) // 12}-{(month - back - 1) % 12 + 1:02d}" for back in (1, 2, 3)]
    quiet = sum(received.get(name, 0) < 0.2 * busiest for name in last_three)
    if quiet < 2 or sum(p.amount for p in arrivals) < 0.5 * busiest:
        return []
    how_long = "for the last three months" if quiet == 3 else "in two of the last three months"
    text = f"The account was almost silent {how_long}, and then received a large sum."
    return [Sign("silent_before", Weight.WEAK, text, (account.id,))]


def _identity_signs(account: AccountRecord, first_arrival, phones: Mapping[str, str]) -> list[Sign]:
    signs = []
    if account.sim_changed and timedelta(0) <= first_arrival - account.sim_changed <= timedelta(days=7):
        text = "The SIM on this account was changed in the week before. Alone this means little."
        signs.append(Sign("sim_changed", Weight.WEAK, text, (account.id,)))
    if (first_arrival.date() - account.opened).days < 90:
        text = f"The account was opened recently, on {account.opened:%d %B %Y}."
        signs.append(Sign("new_account", Weight.WEAK, text, (account.id,)))
    sharing = [other for other, phone in phones.items() if other != account.id and phone and phone == account.phone]
    if sharing:
        text = "Another account in this trail has the same registered phone. Families share phones, so this is weak."
        signs.append(Sign("shared_phone", Weight.WEAK, text, (account.id, *sharing)))
    return signs


def _ordinary_business(account: AccountRecord, payments: list[Payment], arrivals: list[Payment]) -> Sign | None:
    """A shop or agent whose takings tonight fit its past months."""
    if account.type.upper() not in _SHOP_TYPES:
        return None
    this_month = f"{arrivals[0].at:%Y-%m}"
    past = [month for month in account.months if month.month < this_month]
    usual = usual_month(account, this_month)
    if len(past) < 3 or sum(payment.amount for payment in arrivals) > usual:
        return None
    kind = "agent" if account.type.upper() == "AGENT" else "shop"
    text = f"This is a working {kind}: it received about {taka(usual)} a month for {len(past)} months, and this fits."
    return Sign("ordinary_business", Weight.FOR_THE_ACCOUNT, text, (account.id,))


def earlier_dealings(payments: Iterable[Payment], one: str, other: str, before) -> list[Payment]:
    """Payments between two accounts on earlier days. Same-day test payments don't count as knowing someone."""
    return [
        payment
        for payment in payments
        if {payment.source, payment.target} == {one, other} and payment.at < before - _TONIGHT
    ]
