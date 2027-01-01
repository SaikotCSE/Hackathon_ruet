"""Ends a case: an honest outcome, a message to each caller and a report to the bank."""

from collections.abc import Mapping
from enum import StrEnum

from sqlalchemy import update

from app.city.client import CityError
from app.engine.casefile import CaseFile
from app.engine.reading import Language
from app.engine.signs import AccountCheck
from app.engine.tables import Message
from app.engine.templates import ready_text
from app.engine.timeline import StepKind, add_step, taka
from app.engine.trace import SMALL_PAYMENT, Trace
from app.engine.writing import write_closing
from app.llm.recorder import Subject


class Outcome(StrEnum):
    """Our own outcomes. Several of them share one of the city's fixed values."""

    RECOVERED = "recovered"
    PARTIAL = "partial"
    LOST = "lost"
    SPENT = "spent"  # the money became an honest shop's takings
    REJECTED = "rejected"
    NOT_FOUND = "not_found"
    PRIVATE = "private"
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
    Outcome.NO_FREEZE: "REJECTED",
    Outcome.RELEASED: "RELEASED",
    Outcome.RELEASE_REFUSED: "RELEASE_REFUSED",
}
_TEMPLATE = {outcome: outcome.name for outcome in Outcome} | {Outcome.SPENT: "LOST"}
_SAFETY_ADVICE = "Advice: file a police report (GD) and keep a copy. Never share a code or PIN. Change the PIN now."


async def close_case(
    file: CaseFile,
    outcome: Outcome,
    *,
    stolen: int = 0,
    frozen: int = 0,
    amount: int = 0,
    checks: Mapping[str, AccountCheck] | None = None,
    trace: Trace | None = None,
    reasons_for_caller: list[str] | None = None,
    reasons_for_bank: list[str] | None = None,
    evidence: list[str] | None = None,
) -> None:
    """Texts are saved before the case is closed, so a retry sends the same words and costs nothing."""
    run, case = file.run, file.case
    first = file.messages[0]
    texts = case.facts.get("closing")
    if texts is None:
        for_caller = [
            *_facts_for_caller(file, outcome, stolen, frozen, amount, trace),
            *(reasons_for_caller or []),
        ]
        for_bank = [*_facts_for_bank(file, outcome, checks or {}, trace), *(reasons_for_bank or [])]
        texts = await _write(file, outcome, for_caller, for_bank, stolen, frozen, amount)
        await file.remember(closing=texts)
    about_relative = _writes_for_someone_else(first)
    message = ready_text("RELATIVE", language_of(first)) if about_relative else texts["caller"]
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
        await file.save(
            session,
            outcome=outcome,
            closed_at=run.now,
            message_to_caller=message,
            report_to_bank=texts["bank"],
            urgent=None,
        )
        await session.execute(update(Message).where(Message.id == first.id).values(reply=message, replied_at=run.now))
        add_step(
            session,
            run,
            StepKind.CLOSED,
            f"Closed the case: {outcome.replace('_', ' ')}",
            texts["bank"],
            case_id=case.id,
            evidence=closing["evidence"],
            unsure=case.unsure,
        )
    for other in file.messages[1:]:
        text = ready_text("RELATIVE", language_of(other)) if _writes_for_someone_else(other) else texts["caller"]
        await send_reply(file, other, text)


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


async def _write(
    file: CaseFile, outcome: Outcome, for_caller: list[str], for_bank: list[str], stolen: int, frozen: int, amount: int
) -> dict[str, str]:
    message = file.main_message
    private_names = {
        record.owner
        for record in file.run.records.known_accounts()
        if record.owner and record.customer_id != message.customer["id"]
    }
    written = await write_closing(
        file.run.services.llm,
        for_caller,
        for_bank,
        language_of(message),
        set(message.customer["accounts"]),
        private_names,
        Subject(file.run.session_id, file.case.id),
    )
    amounts = {"stolen": taka(stolen), "frozen": taka(frozen), "amount": taka(amount)}
    ready = ready_text(_TEMPLATE[outcome], language_of(message), **amounts)
    return {
        "caller": (written and written.message_to_caller) or ready,
        "bank": written.report_to_bank if written else " ".join(for_bank),
    }


def _facts_for_caller(
    file: CaseFile, outcome: Outcome, stolen: int, frozen: int, amount: int, trace: Trace | None
) -> list[str]:
    facts = {
        Outcome.RECOVERED: [
            f"The caller's {taka(stolen)} was followed, and {taka(frozen)}, which is all of it, is now frozen.",
            "The bank will contact the caller about returning it. That decision is not made yet.",
        ],
        Outcome.PARTIAL: [
            f"{taka(stolen)} was taken. {taka(frozen)} of it is now frozen. The rest was gone before a freeze worked.",
            "The bank will contact the caller about the frozen part. That decision is not made yet.",
        ],
        Outcome.LOST: [f"The caller's {taka(stolen)} was followed, but it was gone before a freeze could work."],
        Outcome.SPENT: [
            f"The caller's {taka(stolen)} was paid to a working business. The rules don't allow freezing an honest "
            "business's income, even if the money was stolen first.",
            "The caller can ask the bank's complaint desk for help.",
        ],
        Outcome.REJECTED: ["The bank's records don't show a theft, so nobody's money was frozen."],
        Outcome.NOT_FOUND: [
            "We looked through the caller's accounts and did not find the payment they describe.",
            "They can write again with the amount, the time or the transaction id.",
        ],
        Outcome.PRIVATE: [
            "We can't share anything about another person's account, whoever is asking.",
            "The owner can write from their own login and can change their PIN right away.",
        ],
        Outcome.NO_FREEZE: ["No money is frozen in the caller's accounts."],
        Outcome.RELEASED: [f"{taka(amount)} was frozen. We checked where it came from and released it. We are sorry."],
        Outcome.RELEASE_REFUSED: [f"The {taka(amount)} stays frozen for now."],
    }[outcome]
    claimed = (file.main_message.reading or {}).get("amount_total")
    if claimed:
        facts.insert(0, f"The caller wrote about {taka(claimed)}.")
    if outcome == Outcome.REJECTED:
        facts += _caller_safe_reasons(file)
    if outcome in (Outcome.RECOVERED, Outcome.PARTIAL, Outcome.LOST, Outcome.SPENT):
        facts.append(_SAFETY_ADVICE)
    return facts


def _caller_safe_reasons(file: CaseFile) -> list[str]:
    """The caller may hear about their own account's history, but nothing about the receiver."""
    reasons = []
    for verdict in file.case.facts.get("verdicts", {}).values():
        for condition in verdict["conditions"]:
            if condition["holds"] is False and "already dealt with" in condition["reason"]:
                count = len(condition["evidence"])
                reasons.append(
                    f"The caller's own account shows at least {count} earlier payment(s) to the same account."
                )
    reasons.append("If this is about goods or a service, the seller or the bank's complaint desk can help.")
    return reasons


def _facts_for_bank(
    file: CaseFile, outcome: Outcome, checks: Mapping[str, AccountCheck], trace: Trace | None
) -> list[str]:
    facts = [f"Outcome: {outcome.replace('_', ' ')}."]
    facts += [f"The caller's claim: {(m.reading or {}).get('summary', 'not read')}" for m in file.messages]
    for ref, verdict in file.case.facts.get("verdicts", {}).items():
        facts.append(f"{ref} was judged as: {verdict['verdict'].replace('_', ' ')}.")
        facts += [condition["reason"] for condition in verdict["conditions"]]
    if trace:
        for hop in trace.hops:
            facts.append(
                f"{hop.payment.at:%H:%M}: {taka(hop.stolen)} moved from {hop.payment.source} to "
                f"{hop.payment.target or 'an account we cannot see'} ({hop.payment.ref})."
            )
        facts += [
            f"{taka(holding.remaining)} is still in {account_id}."
            for account_id, holding in trace.holdings.items()
            if holding.remaining >= SMALL_PAYMENT
        ]
    for freeze in file.freezes:
        facts.append(
            f"Freeze {freeze.freeze_id}: {taka(freeze.amount)} in {freeze.account_id} under {freeze.basis}, "
            f"{freeze.kind.lower()}, now {freeze.status.lower().replace('_', ' ')}."
        )
    for action in file.actions:
        if (action.result or {}).get("status") == "REJECTED":
            facts.append(f"{action.bank} refused a {action.type.lower()} ({action.result.get('reason')}).")
    if file.case.unsure:
        facts.append(f"Not sure: {file.case.unsure}")
    return facts


def _evidence(file: CaseFile) -> list[str]:
    refs = list(file.case.facts.get("refs", []))
    for freeze in file.freezes:
        refs += freeze.evidence
    refs += file.statement_evidence()
    return list(dict.fromkeys(refs))
