"""One live run: its clock, its records and its rules. Every case loop works through this object."""

from dataclasses import dataclass, field
from datetime import datetime, timedelta

import httpx

from app.city.client import CityClient
from app.city.clock import CityClock
from app.city.records import Records
from app.db import Database
from app.llm.recorder import Llm
from app.rules.model import BankRules, RuleBook

# Cases with a live freeze stay open until this long before the end, in case a rule change needs them.
CLOSING_MINUTES = 6


@dataclass(frozen=True)
class Services:
    db: Database
    city: CityClient
    llm: Llm
    http: httpx.AsyncClient


@dataclass
class Run:
    session_id: int
    run_id: str
    clock: CityClock
    starts_at: datetime
    ends_at: datetime
    connected_banks: frozenset[str]
    services: Services
    records: Records
    rules: RuleBook
    # Documents withdrawn during this run: customers must not get answers from them either.
    withdrawn: frozenset[str] = frozenset()
    bank_silent_since: dict[str, datetime] = field(default_factory=dict)

    @property
    def now(self) -> datetime:
        """City time, never later than the end of the run."""
        return min(self.clock.now(), self.ends_at)

    @property
    def closing_time(self) -> datetime:
        return self.ends_at - timedelta(minutes=CLOSING_MINUTES)

    @property
    def last_moment(self) -> datetime:
        """Until now a case may wait for a bank's answer. After this it couldn't be closed in time."""
        return self.ends_at - timedelta(minutes=2)

    def rules_of(self, bank: str) -> BankRules:
        return self.rules.for_bank(bank, self.now.date())
