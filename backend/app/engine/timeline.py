"""Writes the case timeline: what we learned, decided and did, in words an officer can follow."""

from collections.abc import Iterable
from enum import StrEnum

from sqlalchemy.ext.asyncio import AsyncSession

from app.engine.run import Run
from app.engine.tables import Step


class StepKind(StrEnum):
    MESSAGE = "message"
    READING = "reading"
    LOOKUP = "lookup"
    TRACE = "trace"
    CHECK = "check"
    ASKED = "asked"
    ANSWER = "answer"
    DECISION = "decision"
    ACTION = "action"
    RESULT = "result"
    RULE_CHANGE = "rule_change"
    LINK = "link"
    LESSON = "lesson"
    REPLY = "reply"
    PROBLEM = "problem"
    CLOSED = "closed"


def add_step(
    session: AsyncSession,
    run: Run,
    kind: StepKind,
    title: str,
    detail: str = "",
    *,
    case_id: int | None = None,
    message_row_id: int | None = None,
    evidence: Iterable[str] = (),
    documents: Iterable[str] = (),
    unsure: str | None = None,
    about_bank: str | None = None,
    private: bool = False,
) -> Step:
    step = Step(
        session_id=run.session_id,
        case_id=case_id,
        message_row_id=message_row_id,
        at=run.now,
        kind=kind,
        title=title,
        detail=detail,
        evidence=list(dict.fromkeys(evidence)),
        documents=list(dict.fromkeys(documents)),
        unsure=unsure,
        about_bank=about_bank,
        private=private,
    )
    session.add(step)
    return step


def taka(amount: int) -> str:
    return f"{amount:,} Tk"


def counted(number: int, noun: str) -> str:
    return f"{number} {noun}" if number == 1 else f"{number} {noun}s"
