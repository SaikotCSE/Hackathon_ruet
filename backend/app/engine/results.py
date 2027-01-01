"""Turns what the city answers into statements, freezes and timeline entries."""

from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.engine.run import Run
from app.engine.tables import Action, Freeze, Message, Statement
from app.engine.timeline import StepKind, add_step, taka

_REASONS = {
    "BASIS_INVALID": "the cited document doesn't allow this or isn't in force",
    "EVIDENCE_MISSING": "its rule needs other evidence",
    "POLICE_REPORT_REQUIRED": "the amount needs a police report",
    "OVER_LIMIT": "the amount is more than it allows in one request",
    "WRONG_CHANNEL": "the request came through the wrong desk for this hour",
    "DUPLICATE_REQUEST": "it takes only one request for this account in this case",
    "INSUFFICIENT_BALANCE": "the account no longer has that much free money",
    "FREEZE_ENDED": "the freeze had already ended",
}
_ABOUT = {
    "HOW_IT_HAPPENED": "how it happened",
    "POLICE_REPORT": "the police report",
    "TRANSACTION_ID": "the payment's id",
    "AMOUNT_AND_TIME": "the amount and time",
    "PAYMENT_PROOF": "proof of the payment",
    "RECIPIENT": "who received the money",
    "ONE_TIME_CODE": "the one-time code",
    "RECENT_ACTIVITY": "the account's recent activity",
    "SOURCE_OF_MONEY": "where the money came from",
}


async def apply_result(session: AsyncSession, run: Run, action: Action) -> None:
    result = action.result or {}
    match action.type:
        case "ASK_CALLER":
            _save_answer(
                session,
                run,
                action.case_id,
                action.request["message_id"],
                action.request["info"],
                result,
                action.finished_at,
            )
        case "REQUEST_FREEZE":
            await _freeze_answer(session, run, action, result)
        case "CONFIRM_FREEZE":
            await _confirm_answer(session, run, action, result)
        case "RELEASE_FREEZE":
            await _release_answer(session, run, action, result)
        case "ESCALATE":
            approved = result["status"] == "APPROVED"
            amount = taka(action.request["amount"])
            title = f"Approval given for {amount}" if approved else f"Approval refused for {amount}"
            detail = "Attached to the freeze request." if approved else _reason(result)
            _bank_says(session, run, action, title, detail, evidence=[result["evidence_id"]] if approved else [])


async def apply_update(run: Run, payload: dict, at: datetime) -> int | None:
    """A caller sends something later, such as a police report. Returns the case it belongs to."""
    async with run.services.db.transaction() as session:
        message = await session.scalar(
            select(Message).where(Message.session_id == run.session_id, Message.message_id == payload["message_id"])
        )
        if message is None or message.case_id is None:
            return None
        known = select(Statement.id).where(
            Statement.case_id == message.case_id, Statement.evidence_id == payload["evidence_id"]
        )
        if await session.scalar(known) is None:
            answer = payload | {"status": "AVAILABLE"}
            _save_answer(session, run, message.case_id, message.message_id, payload["info"], answer, at)
        return message.case_id


def _save_answer(
    session: AsyncSession, run: Run, case_id: int, message_id: str, info: str, answer: dict, at: datetime
) -> None:
    status, files = answer["status"], answer.get("attachments") or []
    session.add(
        Statement(
            case_id=case_id,
            message_id=message_id,
            info=info,
            status=status,
            evidence_id=answer.get("evidence_id"),
            text=answer.get("text") or "",
            attachments=files,
            at=at,
        )
    )
    about = _ABOUT.get(info, info.lower())
    title = {
        "AVAILABLE": f"The caller answered about {about}",
        "LATER": f"The caller will send {about} later",
        "NONE": f"The caller has nothing about {about}",
    }[status]
    evidence = [answer.get("evidence_id"), *(file["id"] for file in files)]
    add_step(
        session,
        run,
        StepKind.ANSWER,
        title,
        answer.get("text") or "",
        case_id=case_id,
        evidence=[ref for ref in evidence if ref],
        private=bool(answer.get("text")),
    )


async def _freeze_answer(session: AsyncSession, run: Run, action: Action, result: dict) -> None:
    request = action.request
    account_id, amount, basis = request["account_id"], request["amount"], request["basis"]
    if result["status"] != "ACCEPTED":
        _bank_says(
            session, run, action, f"{action.bank} refused to freeze {taka(amount)} in {account_id}", _reason(result)
        )
        return
    ends_at = None
    if result["kind"] == "TEMPORARY":
        ends_at = action.finished_at + await _how_long_it_lasts(session, run, action.bank, basis)
    freeze = await session.scalar(
        select(Freeze).where(Freeze.session_id == run.session_id, Freeze.freeze_id == result["freeze_id"])
    )
    if freeze is not None:
        freeze.kind, freeze.ends_at, freeze.status = result["kind"], ends_at, "ACTIVE"
        until = f"It now ends at {ends_at:%H:%M}." if ends_at else "It is permanent now."
        _bank_says(session, run, action, f"{action.bank} extended the freeze on {account_id}", until)
        return
    session.add(
        Freeze(
            session_id=run.session_id,
            case_id=action.case_id,
            freeze_id=result["freeze_id"],
            bank=action.bank,
            account_id=account_id,
            amount=amount,
            basis=basis,
            kind=result["kind"],
            status="ACTIVE",
            evidence=request["evidence"],
            placed_at=action.finished_at,
            ends_at=ends_at,
        )
    )
    lasts = f"It is temporary and ends at {ends_at:%H:%M} unless we confirm it." if ends_at else "It is permanent."
    _bank_says(session, run, action, f"{action.bank} froze {taka(amount)} in {account_id}", lasts, documents=(basis,))


async def _how_long_it_lasts(session: AsyncSession, run: Run, bank: str, basis: str) -> timedelta:
    """The document's promise, or less if the bank ended such a freeze sooner before. The API outranks documents.

    Nobody knows when a freeze from an earlier shift was placed, so its end teaches nothing.
    """
    rule = run.rules_of(bank).freeze_rule(basis)
    promised = timedelta(minutes=rule.lasts_minutes if rule and rule.lasts_minutes else 30)
    lapsed = select(func.min(Freeze.ended_at - Freeze.placed_at)).where(
        Freeze.basis == basis, Freeze.kind == "TEMPORARY", Freeze.status == "LAPSED", ~Freeze.earlier_shift
    )
    seen = await session.scalar(lapsed)
    return min(promised, seen) if seen else promised


async def _confirm_answer(session: AsyncSession, run: Run, action: Action, result: dict) -> None:
    freeze = await session.scalar(
        select(Freeze).where(Freeze.session_id == run.session_id, Freeze.freeze_id == action.request["freeze_id"])
    )
    if freeze is None:
        return
    if result["status"] == "ACCEPTED":
        was_temporary = freeze.kind == "TEMPORARY"
        freeze.kind, freeze.status, freeze.ends_at = "PERMANENT", "ACTIVE", None
        freeze.basis, freeze.evidence = action.request["basis"], action.request["evidence"]
        title, detail = (
            f"The freeze on {freeze.account_id} is now permanent"
            if was_temporary
            else f"The freeze on {freeze.account_id} is confirmed under {freeze.basis}",
            f"{taka(freeze.amount)} can't be taken out.",
        )
    else:
        title, detail = f"{action.bank} did not confirm the freeze on {freeze.account_id}", _reason(result)
        if result.get("reason") == "FREEZE_ENDED":
            freeze.status, freeze.ended_at = "LAPSED", action.finished_at
    _bank_says(session, run, action, title, detail, documents=(action.request["basis"],))


async def _release_answer(session: AsyncSession, run: Run, action: Action, result: dict) -> None:
    if result["status"] != "ACCEPTED":
        _bank_says(session, run, action, f"{action.bank} did not release the money", _reason(result))
        return
    freeze = await session.scalar(
        select(Freeze).where(Freeze.session_id == run.session_id, Freeze.freeze_id == action.request["freeze_id"])
    )
    _bank_says(session, run, action, f"{action.bank} released the money", "")
    if freeze is None or freeze.status == "RELEASED":
        return
    freeze.status, freeze.ended_at = "RELEASED", action.finished_at
    if freeze.earlier_shift:
        return
    minutes = int((action.finished_at - freeze.placed_at).total_seconds() // 60)
    add_step(
        session,
        run,
        StepKind.DECISION,
        f"Reversed our freeze on {freeze.account_id}",
        f"We had believed that this was stolen money. {action.request['reason']} "
        f"{taka(freeze.amount)} was locked for {minutes} minutes.",
        case_id=freeze.case_id,
        evidence=(freeze.account_id,),
        documents=("CN-03",),
        about_bank=freeze.bank,
    )


def _reason(result: dict) -> str:
    code = result.get("reason") or "no reason given"
    return f"The bank says {_REASONS.get(code, code)} ({code})."


def _bank_says(
    session: AsyncSession, run: Run, action: Action, title: str, detail: str, *, evidence=None, documents=()
) -> None:
    ids = evidence if evidence is not None else action.request.get("evidence", [])
    add_step(
        session,
        run,
        StepKind.RESULT,
        title,
        detail,
        case_id=action.case_id,
        evidence=ids,
        documents=documents,
        about_bank=action.bank,
    )
