"""All rows of one case, loaded together at the start of each pass of its loop."""

from dataclasses import dataclass

from sqlalchemy import cast, select, update
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession

from app.engine.run import Run
from app.engine.tables import Action, ActionStatus, Case, Freeze, Message, Statement, Step
from app.engine.timeline import StepKind, add_step

LIVE = ("STARTING", "ACTIVE", "UNDER_REVIEW")


@dataclass
class CaseFile:
    run: Run
    case: Case
    messages: list[Message]
    statements: list[Statement]
    actions: list[Action]
    freezes: list[Freeze]

    @classmethod
    async def load(cls, run: Run, case_id: int) -> "CaseFile":
        async with run.services.db.transaction() as session:

            async def rows(table, *order):
                return list(await session.scalars(select(table).where(table.case_id == case_id).order_by(*order)))

            return cls(
                run=run,
                case=await session.get_one(Case, case_id),
                messages=await rows(Message, Message.at, Message.id),
                statements=await rows(Statement, Statement.id),
                actions=await rows(Action, Action.id),
                freezes=await rows(Freeze, Freeze.id),
            )

    # Callers

    @property
    def owner_message(self) -> Message | None:
        """The message of the person whose money or account this is about."""
        return next((m for m in self.messages if not (m.reading or {}).get("for_someone_else")), None)

    @property
    def main_message(self) -> Message:
        return self.owner_message or self.messages[0]

    def answer(self, info: str, message_id: str | None = None) -> Statement | None:
        """The newest usable answer to a question."""
        found = (
            s
            for s in reversed(self.statements)
            if s.info == info and s.status == "AVAILABLE" and message_id in (None, s.message_id)
        )
        return next(found, None)

    @property
    def attachments(self) -> list[dict]:
        """Every file that the callers sent, with a message or with an answer."""
        return [attached for sent in (*self.messages, *self.statements) for attached in sent.attachments]

    def is_answered(self, info: str) -> bool:
        """True once the caller has replied in any way, including "I don't have it"."""
        return any(s.info == info for s in self.statements)

    def statement_evidence(self) -> list[str]:
        """One caller's statement to send as proof. The story itself is the best one."""
        for info in ("HOW_IT_HAPPENED", "SOURCE_OF_MONEY", "AMOUNT_AND_TIME", "TRANSACTION_ID", "RECIPIENT"):
            if (answer := self.answer(info)) and answer.evidence_id:
                return [answer.evidence_id]
        return []

    # Actions and freezes

    def actions_of(self, kind: str, **request) -> list[Action]:
        return [
            action
            for action in self.actions
            if action.type == kind and all(action.request.get(key) == value for key, value in request.items())
        ]

    @property
    def waiting_for(self) -> list[Action]:
        """Actions whose result can still change the case. A watch is not one of them."""
        unfinished = (ActionStatus.PLANNED, ActionStatus.UNCERTAIN, ActionStatus.STARTED)
        return [a for a in self.actions if a.status in unfinished and a.type != "WATCH_ACCOUNT"]

    @property
    def live_freezes(self) -> list[Freeze]:
        return [freeze for freeze in self.freezes if freeze.status in LIVE and not freeze.earlier_shift]

    # Writing

    async def note(self, kind: StepKind, title: str, detail: str = "", **step) -> None:
        async with self.run.services.db.transaction() as session:
            add_step(session, self.run, kind, title, detail, case_id=self.case.id, **step)

    async def note_once(self, kind: StepKind, title: str, detail: str = "", **step) -> None:
        """For findings that every pass makes again."""
        async with self.run.services.db.transaction() as session:
            seen = select(Step.id).where(Step.case_id == self.case.id, Step.title == title, Step.detail == detail)
            if await session.scalar(seen.limit(1)) is None:
                add_step(session, self.run, kind, title, detail, case_id=self.case.id, **step)

    async def save(self, session: AsyncSession | None = None, **values) -> None:
        for name, value in values.items():
            setattr(self.case, name, value)
        query = update(Case).where(Case.id == self.case.id).values(**values)
        if session is not None:
            await session.execute(query)
            return
        async with self.run.services.db.transaction() as own_session:
            await own_session.execute(query)

    async def remember(self, session: AsyncSession | None = None, **facts) -> None:
        """Adds to the facts in the database itself, so another case's link is never overwritten."""
        self.case.facts = {**self.case.facts, **facts}
        query = update(Case).where(Case.id == self.case.id).values(facts=Case.facts.op("||")(cast(facts, JSONB)))
        if session is not None:
            await session.execute(query)
            return
        async with self.run.services.db.transaction() as own_session:
            await own_session.execute(query)
