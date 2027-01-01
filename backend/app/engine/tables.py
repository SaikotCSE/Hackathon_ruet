"""The case record: everything a judge, an officer or a restarted service needs to know."""

from datetime import datetime
from enum import StrEnum

from sqlalchemy import ForeignKey, Index, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base, utc_now


class CaseKind(StrEnum):
    THEFT = "theft"
    RELEASE = "release"
    ACCESS = "access"  # someone asks about an account that isn't theirs


class Message(Base):
    """What a customer wrote, how we read it, and what we answered."""

    __tablename__ = "messages"
    __table_args__ = (UniqueConstraint("session_id", "message_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    session_id: Mapped[int] = mapped_column(ForeignKey("run_sessions.id"))
    message_id: Mapped[str]
    bank: Mapped[str]
    customer: Mapped[dict]
    text: Mapped[str]
    transfer_ref: Mapped[str | None]
    attachments: Mapped[list] = mapped_column(default=list)
    at: Mapped[datetime]
    reading: Mapped[dict | None]
    case_id: Mapped[int | None] = mapped_column(ForeignKey("cases.id"), index=True)
    reply: Mapped[str | None]
    replied_at: Mapped[datetime | None]


class Case(Base):
    __tablename__ = "cases"
    __table_args__ = (Index("ix_cases_session_bank", "session_id", "bank"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    session_id: Mapped[int] = mapped_column(ForeignKey("run_sessions.id"))
    city_case_id: Mapped[str | None]
    kind: Mapped[str]
    bank: Mapped[str]
    opened_at: Mapped[datetime]
    closed_at: Mapped[datetime | None]
    # What the case is about: {"refs": [...], "accounts": [...]} and, once decided, {"verdict": {...}}.
    facts: Mapped[dict] = mapped_column(default=dict)
    summary: Mapped[str] = mapped_column(default="")
    urgent: Mapped[str | None]  # why an officer should look now
    unsure: Mapped[str | None]  # what we couldn't settle
    outcome: Mapped[str | None]
    message_to_caller: Mapped[str | None]
    report_to_bank: Mapped[str | None]


class Statement(Base):
    """One answer from a caller. `status` is LATER until a `CALLER_UPDATE` replaces it."""

    __tablename__ = "statements"

    id: Mapped[int] = mapped_column(primary_key=True)
    case_id: Mapped[int] = mapped_column(ForeignKey("cases.id"), index=True)
    message_id: Mapped[str]
    info: Mapped[str]
    status: Mapped[str]
    evidence_id: Mapped[str | None]
    text: Mapped[str] = mapped_column(default="")
    attachments: Mapped[list] = mapped_column(default=list)
    reading: Mapped[dict | None]
    at: Mapped[datetime]


class ActionStatus(StrEnum):
    PLANNED = "planned"  # saved, not sent yet: also after a restart
    UNCERTAIN = "uncertain"  # sent, no answer: the city may or may not have it
    STARTED = "started"
    DONE = "done"
    FAILED = "failed"  # the city refused the request itself


class Action(Base):
    """An action is saved before it is sent, so a crash can't make us forget or repeat it."""

    __tablename__ = "actions"
    __table_args__ = (UniqueConstraint("case_id", "purpose"), Index("ix_actions_city", "session_id", "city_action_id"))

    id: Mapped[int] = mapped_column(primary_key=True)
    session_id: Mapped[int] = mapped_column(ForeignKey("run_sessions.id"))
    case_id: Mapped[int] = mapped_column(ForeignKey("cases.id"))
    # Says what the action is for, such as "ask MSG-1 POLICE_REPORT". Planning it twice has no effect.
    purpose: Mapped[str]
    type: Mapped[str]
    request: Mapped[dict]
    bank: Mapped[str | None]
    status: Mapped[str] = mapped_column(default=ActionStatus.PLANNED)
    attempts: Mapped[int] = mapped_column(default=0)
    city_action_id: Mapped[str | None]
    ready_at: Mapped[datetime | None]
    result: Mapped[dict | None]
    # True once the result has become a statement or a freeze.
    applied: Mapped[bool] = mapped_column(default=False)
    error: Mapped[str | None]
    planned_at: Mapped[datetime]
    finished_at: Mapped[datetime | None]


class Freeze(Base):
    __tablename__ = "freezes"
    __table_args__ = (UniqueConstraint("session_id", "freeze_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    session_id: Mapped[int] = mapped_column(ForeignKey("run_sessions.id"))
    case_id: Mapped[int] = mapped_column(ForeignKey("cases.id"), index=True)
    freeze_id: Mapped[str]
    bank: Mapped[str]
    account_id: Mapped[str]
    amount: Mapped[int]
    basis: Mapped[str]
    kind: Mapped[str]
    status: Mapped[str]
    evidence: Mapped[list] = mapped_column(default=list)
    placed_at: Mapped[datetime]
    ends_at: Mapped[datetime | None]
    # True for a freeze from before this run, which we can only keep or release.
    earlier_shift: Mapped[bool] = mapped_column(default=False)
    ended_at: Mapped[datetime | None]


class Step(Base):
    """One line of the timeline. Account ids are written in full and masked for each viewer on the server."""

    __tablename__ = "steps"
    __table_args__ = (Index("ix_steps_case", "case_id", "id"), Index("ix_steps_session", "session_id", "id"))

    id: Mapped[int] = mapped_column(primary_key=True)
    session_id: Mapped[int] = mapped_column(ForeignKey("run_sessions.id"))
    case_id: Mapped[int | None] = mapped_column(ForeignKey("cases.id"))
    message_row_id: Mapped[int | None] = mapped_column(ForeignKey("messages.id"))
    at: Mapped[datetime]
    recorded_at: Mapped[datetime] = mapped_column(default=utc_now)
    kind: Mapped[str]
    title: Mapped[str]
    detail: Mapped[str] = mapped_column(default="")
    evidence: Mapped[list] = mapped_column(default=list)
    documents: Mapped[list] = mapped_column(default=list)
    unsure: Mapped[str | None]
    # The bank whose account this step is about, when it isn't the customer's own bank.
    about_bank: Mapped[str | None]
    # True when the text quotes the customer, which only their own bank may read.
    private: Mapped[bool] = mapped_column(default=False)


class LlmCall(Base):
    __tablename__ = "llm_calls"
    __table_args__ = (Index("ix_llm_calls_case", "case_id"), Index("ix_llm_calls_at", "at"))

    id: Mapped[int] = mapped_column(primary_key=True)
    session_id: Mapped[int | None] = mapped_column(ForeignKey("run_sessions.id"))
    case_id: Mapped[int | None] = mapped_column(ForeignKey("cases.id"))
    message_row_id: Mapped[int | None] = mapped_column(ForeignKey("messages.id"))
    purpose: Mapped[str]
    model: Mapped[str]
    key_index: Mapped[int]
    outcome: Mapped[str]
    input_tokens: Mapped[int]
    output_tokens: Mapped[int]
    seconds: Mapped[float]
    cost_usd: Mapped[float]
    at: Mapped[datetime] = mapped_column(default=utc_now)


class RuleChange(Base):
    """A document that replaced another during a run. It counts for that run only."""

    __tablename__ = "rule_changes"
    __table_args__ = (UniqueConstraint("session_id", "n"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    session_id: Mapped[int] = mapped_column(ForeignKey("run_sessions.id"))
    n: Mapped[int]
    at: Mapped[datetime]
    bank: Mapped[str]
    withdrawn: Mapped[str]
    document: Mapped[dict]
    rule: Mapped[dict | None]


class Correction(Base):
    """An officer's word that we judged something wrongly. Later cases of that bank take it into account."""

    __tablename__ = "corrections"

    id: Mapped[int] = mapped_column(primary_key=True)
    bank_id: Mapped[str] = mapped_column(ForeignKey("banks.id"), index=True)
    case_id: Mapped[int] = mapped_column(ForeignKey("cases.id"))
    officer_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    verdict: Mapped[str]
    lesson: Mapped[str]
    features: Mapped[dict]
    created_at: Mapped[datetime] = mapped_column(default=utc_now)
