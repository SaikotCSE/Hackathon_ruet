"""Ends a case: an honest outcome, a message to each caller and a report to the bank."""

from enum import StrEnum

from sqlalchemy import update

from app.city.client import CityError
from app.engine.casefile import CaseFile
from app.engine.reading import Language
from app.engine.report import outcome_name, write_report
from app.engine.tables import CaseKind, Message
from app.engine.templates import ready_text
from app.engine.timeline import StepKind, add_step, taka
from app.engine.trace import Trace


class Outcome(StrEnum):
    """Our own outcomes. Several of them share one of the city's fixed values."""

    RECOVERED = "recovered"
    PARTIAL = "partial"
    LOST = "lost"
    SPENT = "spent"  # the money became an honest shop's takings
    REJECTED = "rejected"
    NOT_FOUND = "not_found"
    PRIVATE = "private"
    SHARED = "shared"  # the caller passed the full check of City Notice 2
    NO_FREEZE = "no_freeze"
    RELEASED = "released"
    RELEASE_REFUSED = "release_refused"


_CITY_OUTCOME = {
    Outcome.RECOVERED: "RECOVERED",
    Outcome.PARTIAL: "PARTIAL",
    Outcome.LOST: "LOST",
    Outcome.SPENT: "LOST",
    Outcome.REJECTED: "REJECTED",
    Outcome.NOT_FOUND: "REJECTED",
    Outcome.PRIVATE: "REJECTED",
    Outcome.SHARED: "REJECTED",  # the city has no better value for "not a theft, and answered"
    Outcome.NO_FREEZE: "REJECTED",
    Outcome.RELEASED: "RELEASED",
    Outcome.RELEASE_REFUSED: "RELEASE_REFUSED",
}


async def close_case(
    file: CaseFile,
    outcome: Outcome,
    *,
    stolen: int = 0,
    frozen: int = 0,
    amount: int = 0,
    for_customer_only: dict[str, str] | None = None,
    trace: Trace | None = None,
    reasons_for_bank: list[str] | None = None,
    evidence: list[str] | None = None,
) -> None:
    """Texts are saved before the case is closed, so a retry sends the same words.

    What is `for_customer_only` is sent, but our own records show dots in its place.
    """
    run, case = file.run, file.case
    first = file.messages[0]
    texts = case.facts.get("closing")
    if texts is None:
        values = {"stolen": taka(stolen), "frozen": taka(frozen), "amount": taka(amount)}
        secret = for_customer_only or {}
        texts = {
            "caller": _for_caller(file, outcome, values | secret),
            "on_record": _for_caller(file, outcome, values | dict.fromkeys(secret, "•••")),
            "bank": write_report(file, outcome, trace, reasons_for_bank or []),
        }
        await file.remember(closing=texts)
    message, on_record = texts["caller"], texts["on_record"]
    if _writes_for_someone_else(first) and outcome not in (Outcome.PRIVATE, Outcome.SHARED):
        message = on_record = ready_text("RELATIVE", language_of(first))
    closing = {
        "outcome": _CITY_OUTCOME[outcome],
        "message_to_caller": message,
        "report_to_bank": texts["bank"],
        "evidence": evidence if evidence is not None else _evidence(file),
    }
    try:
        await run.services.city.close_case(run.run_id, case.city_case_id, closing)
    except CityError as error:
        if error.code not in ("CASE_CLOSED", "RUN_FINISHED"):
            raise
    async with run.services.db.transaction() as session:
        if for_customer_only:
            await file.remember(session, closing={**texts, "caller": texts["on_record"]})
        await file.save(
            session,
            outcome=outcome,
            closed_at=run.now,
            message_to_caller=on_record,
            report_to_bank=texts["bank"],
            urgent=None,
        )
        await session.execute(update(Message).where(Message.id == first.id).values(reply=on_record, replied_at=run.now))
        add_step(
            session,
            run,
            StepKind.CLOSED,
            f"Closed the case: {outcome_name(outcome).lower()}",
            texts["bank"],
            case_id=case.id,
            evidence=closing["evidence"],
            unsure=case.unsure,
        )
    for other in file.messages[1:]:
        await send_reply(file, other, _for_later_message(first, other, outcome, texts["caller"]))


async def close_unfinished(file: CaseFile) -> None:
    """The last resort when a case keeps failing. It uses as little as possible, so it can't fail the same way."""
    run, case, first = file.run, file.case, file.messages[0]
    kept = sum(f.amount for f in file.freezes if f.status == "ACTIVE" and f.kind == "PERMANENT")
    if case.kind == CaseKind.THEFT:
        outcome = Outcome.PARTIAL if kept else Outcome.LOST
    else:
        outcome = Outcome.RELEASE_REFUSED if case.kind == CaseKind.RELEASE else Outcome.PRIVATE
    report = f"Our system couldn't finish this case. {taka(kept)} is frozen. An officer should look at it now."
    message = ready_text("SENT_TO_BRANCH", language_of(first))
    closing = {
        "outcome": _CITY_OUTCOME[outcome],
        "message_to_caller": message,
        "report_to_bank": report,
        "evidence": [],
    }
    await run.services.city.close_case(run.run_id, case.city_case_id, closing)
    async with run.services.db.transaction() as session:
        await file.save(
            session,
            outcome=outcome,
            closed_at=run.now,
            message_to_caller=message,
            report_to_bank=report,
            unsure="Our system failed on this case, so its outcome says only what was frozen.",
        )
        add_step(session, run, StepKind.PROBLEM, "We couldn't finish this case", report, case_id=case.id)


async def send_reply(file: CaseFile, message: Message, text: str) -> None:
    run = file.run
    try:
        await run.services.city.reply(run.run_id, message.message_id, text)
    except CityError as error:
        if error.code != "RUN_FINISHED":
            raise
    async with run.services.db.transaction() as session:
        await session.execute(update(Message).where(Message.id == message.id).values(reply=text, replied_at=run.now))
        add_step(session, run, StepKind.REPLY, "Replied to the caller", text, case_id=file.case.id, private=True)


def language_of(message: Message) -> Language:
    return Language((message.reading or {}).get("language", Language.ENGLISH))


def _writes_for_someone_else(message: Message) -> bool:
    return bool((message.reading or {}).get("for_someone_else"))


def _for_later_message(first: Message, message: Message, outcome: Outcome, text: str) -> str:
    """Several people can write about one case. Details are only for the one who passed the check, and only once."""
    if outcome == Outcome.SHARED:
        same_caller = message.customer["id"] == first.customer["id"]
        return ready_text("ALREADY_OPEN" if same_caller else "PRIVATE", language_of(message))
    return ready_text("RELATIVE", language_of(message)) if _writes_for_someone_else(message) else text


def _for_caller(file: CaseFile, outcome: Outcome, values: dict[str, str]) -> str:
    """Fixed texts, so nothing about another person can slip into a reply."""
    earlier = _earlier_payments(file) if outcome == Outcome.REJECTED else 0
    name = "REJECTED_PAID_BEFORE" if earlier else outcome.name
    if outcome == Outcome.REJECTED and any(freeze.status == "RELEASED" for freeze in file.freezes):
        name = "REJECTED_GIVEN_BACK"
    return ready_text(name, language_of(file.main_message), count=str(earlier), **values)


def _earlier_payments(file: CaseFile) -> int:
    """How often the caller paid the same account before. Their own history is theirs to hear."""
    return max(
        (
            len(condition["evidence"])
            for verdict in file.case.facts.get("verdicts", {}).values()
            for condition in verdict["conditions"]
            if condition["holds"] is False and "already dealt with" in condition["reason"]
        ),
        default=0,
    )


def _evidence(file: CaseFile) -> list[str]:
    refs = list(file.case.facts.get("refs", []))
    for freeze in file.freezes:
        refs += freeze.evidence
    refs += file.statement_evidence()
    return list(dict.fromkeys(refs))
