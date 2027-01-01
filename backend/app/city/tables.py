"""Runs and the events they sent. Every other record belongs to one `RunSession`."""

from datetime import datetime
from enum import StrEnum

from sqlalchemy import ForeignKey, Index, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.city.clock import CityClock
from app.db import Base, utc_now


class RunStatus(StrEnum):
    JOINING = "joining"
    RUNNING = "running"
    ENDED = "ended"


class RunSession(Base):
    """One play of a problem. `run_id` repeats between servers and restarts, so it isn't a key."""

    __tablename__ = "run_sessions"
    __table_args__ = (Index("ix_run_sessions_lookup", "server", "run_id", "id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    server: Mapped[str]
    run_id: Mapped[str]
    status: Mapped[str] = mapped_column(default=RunStatus.JOINING)
    # bank id -> token. The token belongs to one run only, so it also tells two runs apart.
    bank_tokens: Mapped[dict] = mapped_column(default=dict)
    starts_at: Mapped[datetime | None]
    ends_at: Mapped[datetime | None]
    seconds_per_minute: Mapped[float] = mapped_column(default=9)
    # The latest pair of matching city and real times, to work out city time in between events.
    clock_city: Mapped[datetime | None]
    clock_real: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(default=utc_now)

    @property
    def clock(self) -> CityClock:
        assert self.clock_city and self.clock_real, "the clock starts with RUN_STARTED"
        return CityClock(self.clock_city, self.clock_real, self.seconds_per_minute)

    @property
    def connected_banks(self) -> set[str]:
        return set(self.bank_tokens)


class Event(Base):
    """The inbox. A row without `processed_at` is work to do, also after a restart."""

    __tablename__ = "events"
    __table_args__ = (
        UniqueConstraint("session_id", "n"),
        Index("ix_events_waiting", "session_id", "n", postgresql_where="processed_at IS NULL"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    session_id: Mapped[int] = mapped_column(ForeignKey("run_sessions.id"))
    n: Mapped[int]
    kind: Mapped[str]
    at: Mapped[datetime]
    payload: Mapped[dict]
    times_received: Mapped[int] = mapped_column(default=1)
    received_at: Mapped[datetime] = mapped_column(default=utc_now)
    processed_at: Mapped[datetime | None]
