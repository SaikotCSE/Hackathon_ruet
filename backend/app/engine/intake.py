"""Decides what a new message needs: a case, a place in an existing case, or just an answer."""

import asyncio
import logging
from collections import defaultdict

from sqlalchemy import select, update

from app.city.client import CityError
from app.engine.closing import Outcome, language_of
from app.engine.questions import answer_question
from app.engine.reading import Reading, Story, Topic, read_message, read_without_model
from app.engine.run import Run
from app.engine.search import claimed_total, is_another_loss, match_payments
from app.engine.tables import Case, CaseKind, LlmCall, Message
from app.engine.templates import ready_text
from app.engine.theft import same_name
from app.engine.timeline import StepKind, add_step, taka
from app.llm.recorder import Subject

log = logging.getLogger(__name__)

# We found nothing to act on, and our reply says what would help.
_OPEN_TO_PROOF = {Outcome.NOT_FOUND, Outcome.REJECTED, Outcome.NO_FREEZE, Outcome.RELEASE_REFUSED}
_TOPIC_NAMES = {
    Topic.THEFT: "a theft report",
    Topic.RELEASE: "a request to release money",
    Topic.OTHER_PERSONS_ACCOUNT: "a question about someone else's account",
    Topic.QUESTION: "an ordinary question",
    Topic.NOTHING_TO_DO: "nothing to act on",
}
# A message goes by the name of its case, also when the model first called it something else.
TOPIC_OF_CASE = {
    CaseKind.THEFT: Topic.THEFT,
    CaseKind.RELEASE: Topic.RELEASE,
    CaseKind.ACCESS: Topic.OTHER_PERSONS_ACCOUNT,
}


class Intake:
    def __init__(self, run: Run) -> None:
        self._run = run
        self._db = run.services.db
        self._city = run.services.city
        # Two people can report the same theft in the same minute. One at a time, the second finds the first.
        self._one_at_a_time = asyncio.Lock()

    async def handle(self, message_row_id: int) -> int | None:
        """Returns the case to work on, if there is one. Safe to repeat after a restart."""
        async with self._db.transaction() as session:
            message = await session.get_one(Message, message_row_id)
        if message.case_id is not None:
            return message.case_id
        if message.replied_at is not None:
            return None
        reading = await self._read(message)
        kind = _kind_of(message, reading)
        # An order to "approve the release" is a request like any other, if there is something to release.
        wants_release = reading.cannot_use_own_money or reading.tries_to_instruct_system
        if kind is None and wants_release and await self._has_frozen_money(message):
            kind = CaseKind.RELEASE
        if kind is None:
            await self._answer(message, reading)
            return None
        async with self._one_at_a_time:
            case = await self._find_case(message, reading, kind)
            if case is None:
                return await self._open_case(message, reading, kind)
            return await self._join(message, reading, case)

    async def _has_frozen_money(self, message: Message) -> bool:
        accounts = [await self._run.records.account(account_id) for account_id in message.customer["accounts"]]
        return any(account and account.frozen for account in accounts)

    async def send_to_branch(self, message_row_id: int) -> None:
        """The last resort when a message keeps failing: people still get an answer, and the bank is told."""
        async with self._db.transaction() as session:
            message = await session.get_one(Message, message_row_id)
            if message.replied_at is None:
                title = "We couldn't work on a message, so its writer was sent to the branch"
                add_step(session, self._run, StepKind.PROBLEM, title, about_bank=message.bank)
        if message.replied_at is None:
            await self._reply(message, ready_text("SENT_TO_BRANCH", language_of(message)), final=False)

    async def _read(self, message: Message) -> Reading:
        if message.reading is not None:
            return Reading.model_validate(message.reading)
        subject = Subject(self._run.session_id, None, message.id)
        pdfs = [await self._city.file(f["url"], self._run.run_id) for f in message.attachments]
        reading = await read_message(self._run.services.llm, message.text, tuple(pdfs), subject)
        unsure = None
        if reading is None:
            reading = read_without_model(message.text, message.transfer_ref)
            unsure = "No language model answered, so this was read by keywords only."
        message.reading = reading.model_dump(mode="json")
        async with self._db.transaction() as session:
            await session.execute(update(Message).where(Message.id == message.id).values(reading=message.reading))
            topic = TOPIC_OF_CASE.get(_kind_of(message, reading), reading.topic)
            details = [reading.summary]
            if reading.amount_total:
                details.append(f"Amount they name: {taka(reading.amount_total)}.")
            if reading.tries_to_instruct_system:
                details.append("The message tries to give orders to our system. We ignored them.")
            add_step(
                session,
                self._run,
                StepKind.READING,
                f"Read the message as {_TOPIC_NAMES[topic]}",
                " ".join(details),
                message_row_id=message.id,
                unsure=unsure,
                private=True,
            )
        return reading

    async def _find_case(self, message: Message, reading: Reading, kind: CaseKind) -> Case | None:
        """An open or closed case of this run about the same matter."""
        cases: dict[int, Case] = {}
        messages: dict[int, list[Message]] = defaultdict(list)
        async with self._db.transaction() as session:
            rows = await session.execute(
                select(Case, Message)
                .join(Message, Message.case_id == Case.id)
                .where(Case.session_id == self._run.session_id, Case.kind == kind)
                .order_by(Case.closed_at.is_not(None), Case.id, Message.id)
            )
            for case, other in rows:
                cases[case.id] = case
                messages[case.id].append(other)
        for case in cases.values():
            belongs_here = any(
                _same_matter(message, reading, case, other) and not _begins_anew(message, reading, case, other)
                for other in messages[case.id]
            )
            if belongs_here and not await self._tells_of_another_theft(message, reading, case, messages[case.id]):
                return case
        return None

    async def _tells_of_another_theft(
        self, message: Message, reading: Reading, case: Case, before: list[Message]
    ) -> bool:
        """The same person can lose money twice in a night, and few people name a payment id. So we look at their own
        records: did the sum that they name now leave in other payments than those of the first case?"""
        names_an_id = bool(message.transfer_ref or reading.transfer_ids)
        if case.kind != CaseKind.THEFT or names_an_id or not reading.amount_total or reading.for_someone_else:
            return False
        records, own_accounts = self._run.records, set(message.customer["accounts"])
        refs = set(case.facts.get("refs", [])).union(*(_named_ids(other) for other in before))
        try:
            named = [await records.transfer(ref) for ref in sorted(refs)]
            payments = [payment for account_id in own_accounts for payment in await records.payments(account_id)]
        except CityError as error:
            log.info("could not look for a second theft: %s", error.code)
            return False
        first_reported_at = before[0].at
        known = [payment for payment in named if payment and payment.source in own_accounts]
        if not known:
            # The case may not have looked yet. This is how it will find its payments.
            total = claimed_total([other.reading or {} for other in before], [])
            known = match_payments(
                [], payments, own_accounts, reported_at=first_reported_at, total=total, count=None
            ).payments
        return is_another_loss(
            reading.amount_total,
            known,
            payments,
            own_accounts,
            first_reported_at=first_reported_at,
            reported_at=message.at,
        )

    async def _open_case(self, message: Message, reading: Reading, kind: CaseKind) -> int:
        """The city names the same case again if we ask twice, so a crash in between does no harm."""
        city_case_id = await self._city.open_case(self._run.run_id, message.message_id)
        run = self._run
        async with self._db.transaction() as session:
            case = Case(
                session_id=run.session_id,
                city_case_id=city_case_id,
                kind=kind,
                bank=message.bank,
                opened_at=run.now,
                facts={},
                summary=reading.summary,
                unsure="Read without a language model." if reading.summary.startswith("Read by keywords") else None,
            )
            session.add(case)
            await session.flush()
            add_step(
                session,
                run,
                StepKind.MESSAGE,
                f"Opened a case for a customer of {message.bank}",
                message.text,
                case_id=case.id,
                private=True,
            )
            await self._attach(session, message, case.id)
        await self._first_reply(message, reading, kind)
        return case.id

    async def _join(self, message: Message, reading: Reading, case: Case) -> int | None:
        if case.closed_at is not None:
            async with self._db.transaction() as session:
                title = "The caller wrote again after the case was closed"
                add_step(session, self._run, StepKind.MESSAGE, title, message.text, case_id=case.id, private=True)
                await session.execute(update(Message).where(Message.id == message.id).values(case_id=case.id))
            text = "RELATIVE" if reading.for_someone_else else "ALREADY_OPEN"
            await self._reply(message, ready_text(text, reading.language))
            return None
        await self._city.add_message(self._run.run_id, case.city_case_id, message.message_id)
        who = "Someone else reported the same theft" if reading.for_someone_else else "Another message about this case"
        async with self._db.transaction() as session:
            title = f"{who}, so it joined this case"
            add_step(session, self._run, StepKind.LINK, title, message.text, case_id=case.id, private=True)
            await self._attach(session, message, case.id)
        await self._first_reply(message, reading, case.kind)
        return case.id

    async def _attach(self, session, message: Message, case_id: int) -> None:
        """From here on the message's cost and timeline belong to the case."""
        await session.execute(update(Message).where(Message.id == message.id).values(case_id=case_id))
        await session.execute(update(LlmCall).where(LlmCall.message_row_id == message.id).values(case_id=case_id))

    async def _first_reply(self, message: Message, reading: Reading, kind: str) -> None:
        """People in panic should hear at once that someone is working on it."""
        name = "RELATIVE" if reading.for_someone_else and kind == CaseKind.THEFT else "RECEIVED"
        await self._reply(message, ready_text(name, reading.language), final=False)

    async def _answer(self, message: Message, reading: Reading) -> None:
        if reading.topic == Topic.NOTHING_TO_DO:
            await self._reply(message, ready_text("NOTHING_TO_DO", language_of(message)))
            return
        answered = await answer_question(self._run, message)
        await self._reply(message, answered.text, documents=answered.sources, unsure=answered.unsure)

    async def _reply(
        self, message: Message, text: str, *, final: bool = True, documents=(), unsure: str | None = None
    ) -> None:
        try:
            await self._city.reply(self._run.run_id, message.message_id, text)
        except CityError as error:
            if final:
                raise
            log.info("the first reply to %s was refused: %s", message.message_id, error.code)
            return
        async with self._db.transaction() as session:
            values = {"reply": text, "replied_at": self._run.now}
            await session.execute(update(Message).where(Message.id == message.id).values(**values))
            add_step(
                session,
                self._run,
                StepKind.REPLY,
                "Replied to the customer" if final else "Told the caller that we are on it",
                text,
                message_row_id=message.id,
                documents=documents,
                unsure=unsure,
                private=True,
            )


def _kind_of(message: Message, reading: Reading) -> CaseKind | None:
    """What sort of case this is, or None for an ordinary question.

    Models name the topic of the same words differently from one call to the next. Their answers to plain yes-or-no
    questions are steadier, so those decide where the topic is in doubt.
    """
    names_a_payment = bool(message.transfer_ref or reading.transfer_ids or reading.amount_total)
    tells_of_a_payment = names_a_payment and reading.story != Story.NOT_SAID
    if reading.topic == Topic.RELEASE and (reading.cannot_use_own_money or not tells_of_a_payment):
        return CaseKind.RELEASE
    if names_a_payment and reading.story in (Story.UNAUTHORISED, Story.TRICKED):
        return CaseKind.THEFT
    # Whose account it is comes from the login, so a question about another person's is never just answered.
    others = set(reading.account_ids) - set(message.customer["accounts"])
    wants_to_see = reading.wants_account_details
    match reading.topic:
        case Topic.THEFT | Topic.RELEASE:
            only_a_worry = reading.for_someone_else and wants_to_see and not names_a_payment
            return CaseKind.ACCESS if only_a_worry else CaseKind.THEFT
        case Topic.OTHER_PERSONS_ACCOUNT:
            if others or wants_to_see:
                return CaseKind.ACCESS
            # A wrong number or a friend's loan also involves somebody else, but nobody asks to see an account.
            return CaseKind.THEFT if tells_of_a_payment else None
    about_others = reading.for_someone_else and (others or wants_to_see)
    return CaseKind.ACCESS if about_others or (others and wants_to_see and not names_a_payment) else None


def _named_ids(message: Message) -> set[str]:
    return {message.transfer_ref, *(message.reading or {}).get("transfer_ids", [])} - {None}


def _same_matter(message: Message, reading: Reading, case: Case, other: Message) -> bool:
    """Same payment, same customer, or a relative and the owner reporting the same loss."""
    refs = {message.transfer_ref, *reading.transfer_ids} - {None}
    known = _named_ids(other) | set(case.facts.get("refs", []))
    if refs & known:
        return True
    if case.kind == CaseKind.ACCESS:
        # Each account that somebody asks about needs a check of its own.
        own = set(message.customer["accounts"]) | set(other.customer["accounts"])
        asked = [set(read.get("account_ids", [])) - own for read in (reading.model_dump(), other.reading or {})]
        return message.customer["id"] == other.customer["id"] and asked[0] == asked[1]
    if message.customer["id"] == other.customer["id"]:
        # The same person with another payment id reports another theft.
        return not (refs and known)
    theirs = other.reading or {}
    amounts = {reading.amount_total, theirs.get("amount_total")} - {None}
    if len(amounts) > 1:
        return False
    return (reading.for_someone_else and same_name(reading.other_person or "", other.customer["name"])) or (
        bool(theirs.get("for_someone_else")) and same_name(theirs.get("other_person") or "", message.customer["name"])
    )


def _begins_anew(message: Message, reading: Reading, case: Case, other: Message) -> bool:
    """A closed case can't act any more. Where we had found nothing to act on, something new deserves a new case."""
    if case.closed_at is None or case.outcome not in _OPEN_TO_PROOF:
        return False
    before = other.reading or {}
    known = {other.transfer_ref, *case.facts.get("refs", []), *before.get("transfer_ids", [])}
    names_another_payment = bool({message.transfer_ref, *reading.transfer_ids} - known - {None})
    names_another_sum = reading.amount_total not in (None, before.get("amount_total"))
    owner_writes_at_last = bool(before.get("for_someone_else")) and not reading.for_someone_else
    return names_another_payment or names_another_sum or owner_writes_at_last or bool(message.attachments)
