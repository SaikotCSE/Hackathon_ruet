"""The banks' records as typed objects, with a short memory so one case doesn't ask twice."""

import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from app.city.client import TRANSFERS_PER_PAGE, CityClient, CityError, DidNotHappen, OutcomeUnknown
from app.engine.trace import CASH, Payment

# More than the busiest account of the practice cases ever needs. It only keeps a mistake from reading forever.
_MAX_PAGES = 10

BANK_OF_PREFIX = {"BC": "BCB", "DW": "DOEL", "NB": "NEON", "OH": "OHB", "SK": "SKY"}


def bank_of(account_id: str) -> str:
    return BANK_OF_PREFIX.get(account_id[:2], "")


@dataclass(frozen=True)
class Month:
    month: str
    received: int
    sent: int
    count: int


@dataclass(frozen=True)
class AccountRecord:
    """A bank that isn't connected shows no owner, phone or balance: those stay None."""

    id: str
    bank: str
    type: str
    opened: date
    months: tuple[Month, ...]
    owner: str | None = None
    customer_id: str | None = None
    phone: str | None = None
    sim_changed: datetime | None = None
    balance: int | None = None
    freezes: tuple[dict, ...] = ()

    @property
    def is_visible(self) -> bool:
        return self.owner is not None

    @property
    def frozen(self) -> int:
        return sum(f["amount"] for f in self.freezes if f["status"] in ("ACTIVE", "STARTING", "UNDER_REVIEW"))

    @property
    def available(self) -> int | None:
        return None if self.balance is None else max(0, self.balance - self.frozen)


class Records:
    """Lookups for one run. Transfers never change; accounts are remembered for `max_age` seconds."""

    def __init__(self, city: CityClient, run_id: str, max_age: float) -> None:
        self._city = city
        self._run = run_id
        self._max_age = max_age
        self._transfers: dict[str, Payment] = {}
        self._accounts: dict[str, tuple[float, AccountRecord]] = {}
        self._payments: dict[str, tuple[float, tuple[Payment, ...]]] = {}
        # Everything we have read about an account so far, by payment id, without a gap since the oldest.
        self._history: dict[str, dict[str, Payment]] = {}

    def forget(self, account_id: str) -> None:
        """Something happened on this account, so the next look must be a new one."""
        if account_id in self._accounts:
            self._accounts[account_id] = (float("-inf"), self._accounts[account_id][1])
        self._payments.pop(account_id, None)

    async def transfer(self, ref: str) -> Payment | None:
        if ref not in self._transfers:
            try:
                found = await self._city.transfer(self._run, ref)
            except CityError as error:
                if isinstance(error, DidNotHappen | OutcomeUnknown):
                    raise
                return None
            self._transfers[ref] = Payment(
                ref=found["ref"],
                at=datetime.fromisoformat(found["at"]),
                amount=found["amount"],
                source=found["from_account"],
                source_bank=found["from_bank"],
                target=found["to_account"],
                target_bank=found["to_bank"],
                memo=found.get("memo") or "",
            )
        return self._transfers[ref]

    async def account(self, account_id: str, *, fresh: bool = False) -> AccountRecord | None:
        remembered = self._accounts.get(account_id)
        if remembered and not fresh and time.monotonic() - remembered[0] < self._max_age:
            return remembered[1]
        try:
            found = await self._city.account(self._run, account_id)
        except CityError as error:
            if isinstance(error, DidNotHappen | OutcomeUnknown):
                raise
            return None
        record = _account_from(found)
        self._accounts[account_id] = (time.monotonic(), record)
        return record

    async def payments(self, account_id: str, *, fresh: bool = False) -> tuple[Payment, ...]:
        """All payments of an account, oldest first."""
        remembered = self._payments.get(account_id)
        if remembered and not fresh and time.monotonic() - remembered[0] < self._max_age:
            return remembered[1]
        unread = await self._unread(account_id)
        history = self._history[account_id] = self._history.get(account_id, {}) | unread
        payments = tuple(sorted(history.values(), key=lambda p: (p.at, p.ref)))
        self._payments[account_id] = (time.monotonic(), payments)
        return payments

    async def _unread(self, account_id: str) -> dict[str, Payment]:
        """The newest payments, page after page, back to those that we have read before or to the very first one."""
        known, found, until = self._history.get(account_id, {}), {}, None
        for _ in range(_MAX_PAGES):
            rows = await self._city.account_transfers(self._run, account_id, until)
            page = {row["ref"]: _payment_from(account_id, row) for row in rows}
            nothing_new = page.keys() <= found.keys()
            found |= page
            if len(rows) < TRANSFERS_PER_PAGE or nothing_new or page.keys() & known.keys():
                break
            # One second more, so that no other payment of the same moment is left out.
            until = min(payment.at for payment in page.values()) + timedelta(seconds=1)
        return found


def _account_from(found: dict) -> AccountRecord:
    return AccountRecord(
        id=found["account_id"],
        bank=found["bank"],
        type=found["type"],
        opened=date.fromisoformat(found["opened"][:10]),
        months=tuple(Month(m["month"], m["in"], m["out"], m["count"]) for m in found["monthly"]),
        owner=found.get("owner"),
        customer_id=found.get("customer_id"),
        phone=found.get("phone"),
        sim_changed=datetime.fromisoformat(found["sim_changed"]) if found.get("sim_changed") else None,
        balance=found.get("balance"),
        freezes=tuple(found.get("freezes") or found.get("own_freezes") or ()),
    )


def _payment_from(account_id: str, row: dict) -> Payment:
    bank, other, other_bank = bank_of(account_id), row.get("other"), row["other_bank"]
    if other is None and other_bank == CASH:
        other = CASH
    going_out = row["dir"] == "OUT"
    return Payment(
        ref=row["ref"],
        at=datetime.fromisoformat(row["at"]),
        amount=row["amount"],
        source=account_id if going_out else other,
        source_bank=bank if going_out else other_bank,
        target=other if going_out else account_id,
        target_bank=other_bank if going_out else bank,
        memo=row.get("memo") or "",
        dealt_before=row.get("dealt_before"),
    )
