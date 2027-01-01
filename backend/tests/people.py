"""Invented accounts and payments for the tests. None of them comes from the Test Runner."""

from datetime import date, datetime, timedelta

from app.city.records import AccountRecord, Month, bank_of
from app.db import CITY_TIMEZONE
from app.engine.signs import AccountCheck, Nature, Sign, Weight
from app.engine.trace import CASH, Payment

START = datetime(2027, 3, 10, 22, 0, tzinfo=CITY_TIMEZONE)

VICTIM = "BC-0001"
MULE = "DW-0002"
SECOND_MULE = "NB-0003"
SHOP = "NB-0004"


def minute(after: float) -> datetime:
    return START + timedelta(minutes=after)


def paid(ref: str, source: str, target: str | None, amount: int, after: float, memo: str = "") -> Payment:
    target_bank = "" if target in (None, CASH) else bank_of(target)
    return Payment(ref, minute(after), amount, source, bank_of(source), target, target_bank, memo)


def account(account_id: str, kind: str = "PERSONAL", usual: int = 6_000, **changes) -> AccountRecord:
    months = tuple(Month(name, usual, usual, 8) for name in ("2026-10", "2026-11", "2026-12", "2027-01", "2027-02"))
    values = {
        "id": account_id,
        "bank": bank_of(account_id),
        "type": kind,
        "opened": date(2023, 5, 1),
        "months": months,
        "owner": "Invented Person",
        "customer_id": "C-0",
        "phone": None,
        "balance": 500_000,
    }
    return AccountRecord(**values | changes)


def checked(account_id: str, nature: Nature) -> AccountCheck:
    weight = Weight.FOR_THE_ACCOUNT if nature == Nature.ORDINARY else Weight.STRONG
    signs = () if nature == Nature.UNCLEAR else (Sign("invented", weight, "An invented sign.", (account_id,)),)
    return AccountCheck(account_id, bank_of(account_id), nature, signs)
