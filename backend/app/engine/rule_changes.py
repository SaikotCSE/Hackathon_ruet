"""A bank replaces a document during a run. The change counts for that run only."""

import re
from datetime import date
from typing import Literal

from pydantic import BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.city.tables import Event
from app.engine.run import Run
from app.engine.tables import Freeze, RuleChange
from app.engine.timeline import StepKind, add_step, counted
from app.llm.gemini import Prompt
from app.llm.recorder import Subject
from app.llm.router import CAREFUL
from app.rules.book import base_rules, library
from app.rules.model import Evidence, FreezeRule, NightDesk, Requirement, RuleBook, RuleDocument

_YesNo = Literal["yes", "no", "same"]
_AMOUNT = "An amount such as '25000', or 'always', 'never' or 'same'."


class ChangedRule(BaseModel):
    """Only what the new document changes. For everything else the model says "same", and code keeps the old rule."""

    statement: _YesNo = Field(description="Must a freeze request include the caller's statement?")
    account_check: _YesNo = Field(description="Must a freeze request include an account check?")
    police_report_above: str = Field(
        description=f"Above which amount a freeze request needs a police report. {_AMOUNT}"
    )
    approval_above: str = Field(description=f"Above which amount a freeze request needs an approval. {_AMOUNT}")
    most_in_one_request: str = Field(description="The largest amount of one request, or 'no limit' or 'same'.")
    one_request_per_account: _YesNo = Field(description="Is a second request for the same account refused?")
    lasts_minutes: str = Field(
        description="Minutes until a freeze ends by itself, such as '30'. 'permanent' if it doesn't end, or 'same'."
    )
    confirming_needs_police_report_above: str = Field(
        description=f"Above which amount making a temporary freeze permanent needs a police report. {_AMOUNT}"
    )
    night_channel: str = Field(
        description="Hours in which requests must use the channel NIGHT, as 'HH:MM-HH:MM', or 'none' or 'same'."
    )
    summary: str = Field(description="One plain English sentence for a fraud officer: what changed.")


_READ_RULE = """A bank replaced one of its documents. Write down what the NEW DOCUMENT changes about freezing money.

- If the new document doesn't mention something, or says that it stays as before, answer 'same'.
- A limit that is named only to say what it was until now is not a new limit.
- What a release or a confirmation needs is not what a freeze request needs.
- Every request needs a trace, so the form doesn't ask about it. "Only a trace" means no statement and no account check.
- Documents are in Bangla or English. GD is a police report. Write amounts in Taka with plain digits."""


async def rules_with_changes(session: AsyncSession, session_id: int) -> tuple[RuleBook, frozenset[str]]:
    """The prepared rules plus what changed in this run so far. Also used after a restart."""
    book, withdrawn = base_rules(), set()
    changes = await session.scalars(
        select(RuleChange).where(RuleChange.session_id == session_id).order_by(RuleChange.n)
    )
    for change in changes:
        withdrawn.add(change.withdrawn)
        if change.rule:
            book = book.with_change(change.withdrawn, RuleDocument.model_validate(change.rule))
    return book, frozenset(withdrawn)


async def apply_rule_change(run: Run, event: Event) -> None:
    payload = event.payload
    document, withdrawn = payload["document"], payload["withdrawn"]
    async with run.services.db.transaction() as session:
        known = select(RuleChange.id).where(RuleChange.session_id == run.session_id, RuleChange.n == event.n)
        if await session.scalar(known) is not None:
            return
    old = next((doc for doc in run.rules.documents if doc.id == withdrawn), None)
    changed = await _read_rule(run, document, withdrawn, old)
    rule = rule_after(document, old, changed) if old else None
    if rule is not None:
        run.rules = run.rules.with_change(withdrawn, rule)
    run.withdrawn |= {withdrawn}
    under_review = payload["freezes_under_review"]
    async with run.services.db.transaction() as session:
        session.add(
            RuleChange(
                session_id=run.session_id,
                n=event.n,
                at=event.at,
                bank=payload["bank"],
                withdrawn=withdrawn,
                document=document,
                rule=rule.model_dump(mode="json") if rule else None,
            )
        )
        rows = await session.scalars(
            update(Freeze)
            .where(Freeze.session_id == run.session_id, Freeze.freeze_id.in_(under_review))
            .values(status="UNDER_REVIEW")
            .returning(Freeze.case_id)
        )
        title = f"{payload['bank']} replaced {withdrawn} with {document['id']}"
        what = changed.summary if changed else "No model could read it, so we keep the old conditions for now."
        for case_id in {None, *rows}:
            here = f" {counted(len(under_review), 'freeze')} must be confirmed again." if case_id else ""
            add_step(
                session,
                run,
                StepKind.RULE_CHANGE,
                title,
                what + here,
                case_id=case_id,
                documents=(withdrawn, document["id"]),
                unsure=None if changed else "The new rule was not read.",
                about_bank=payload["bank"],
            )


async def _read_rule(run: Run, document: dict, withdrawn: str, old: RuleDocument | None) -> ChangedRule | None:
    old_text = next((doc.text for doc in library() if doc.id == withdrawn), "(not available)")
    pdfs = ()
    if document["attachment"]:
        pdfs = (await run.services.city.file(document["attachment"]["url"], run.run_id),)
    new_text = document["body"] or "See the attached PDF."
    content = (
        f"OLD DOCUMENT {withdrawn}\n{old_text}\n\nCONDITIONS SO FAR\n{_in_words(old)}\n\n"
        f"NEW DOCUMENT {document['id']}\n{new_text}"
    )
    prompt = Prompt(instructions=_READ_RULE, content=content, pdfs=pdfs)
    return await run.services.llm.ask(
        "read rule change", prompt, ChangedRule, CAREFUL, Subject(run.session_id), is_decision=True
    )


def rule_after(document: dict, old: RuleDocument, changed: ChangedRule | None) -> RuleDocument:
    """The new document takes the old one's place. What it doesn't change stays, also if nobody could read it."""
    update = {
        "id": document["id"],
        "issuer": document["issuer"],
        "title": document["title"],
        "effective": date.fromisoformat(document["effective"][:10]),
        "replaces": old.id,
    }
    if changed is not None and old.freeze is not None:
        update["freeze"] = _freeze_after(old.freeze, changed)
    if changed is not None and (hours := re.findall(r"\d{1,2}:\d{2}", changed.night_channel)):
        update["night_desk"] = NightDesk.model_validate({"starts": hours[0].zfill(5), "ends": hours[-1].zfill(5)})
    elif changed is not None and changed.night_channel == "none":
        update["night_desk"] = None
    return old.model_copy(update=update)


def _freeze_after(old: FreezeRule, changed: ChangedRule) -> FreezeRule:
    needs = {need.evidence: need.above for need in old.needs}
    _change(needs, Evidence.STATEMENT, changed.statement)
    _change(needs, Evidence.ACCOUNT_CHECK, changed.account_check)
    _change(needs, Evidence.POLICE_REPORT, changed.police_report_above)
    _change(needs, Evidence.APPROVAL, changed.approval_above)
    lasts_minutes = _number(changed.lasts_minutes, old.lasts_minutes)
    to_confirm = {need.evidence: need.above for need in old.confirm_needs} or {Evidence.TRACE: None}
    _change(to_confirm, Evidence.POLICE_REPORT, changed.confirming_needs_police_report_above)
    one_request = changed.one_request_per_account
    return old.model_copy(
        update={
            "needs": [Requirement(evidence=kind, above=above) for kind, above in needs.items()],
            "max_per_request": _number(changed.most_in_one_request, old.max_per_request),
            "one_request_per_account": old.one_request_per_account if one_request == "same" else one_request == "yes",
            "lasts_minutes": lasts_minutes,
            "renewable": lasts_minutes is not None,
            "confirm_needs": [Requirement(evidence=kind, above=above) for kind, above in to_confirm.items()]
            if lasts_minutes
            else [],
        }
    )


def _change(needs: dict[Evidence, int | None], kind: Evidence, said: str) -> None:
    """`needs` maps each kind of proof to the amount above which it is needed. None means always."""
    if said == "same":
        return
    needs.pop(kind, None)
    amount = _number(said, None)
    if said in ("yes", "always") or amount is not None:
        needs[kind] = amount or None


def _number(said: str, old: int | None) -> int | None:
    """'25,000 Tk' is a number, 'same' the old value, and words such as 'never' or 'permanent' mean none."""
    if said == "same":
        return old
    digits = re.sub(r"\D", "", said)
    return int(digits) if digits else None


def _in_words(old: RuleDocument | None) -> str:
    """The old rule in the words of the form, so the model only has to compare."""
    if old is None or old.freeze is None:
        return "(the old document has no conditions for a freeze request)"
    needs = {need.evidence: need.above or "always" for need in old.freeze.needs}
    to_confirm = {need.evidence: need.above or "always" for need in old.freeze.confirm_needs}
    desk = old.night_desk
    conditions = {
        "statement": "yes" if Evidence.STATEMENT in needs else "no",
        "account_check": "yes" if Evidence.ACCOUNT_CHECK in needs else "no",
        "police_report_above": needs.get(Evidence.POLICE_REPORT, "never"),
        "approval_above": needs.get(Evidence.APPROVAL, "never"),
        "most_in_one_request": old.freeze.max_per_request or "no limit",
        "one_request_per_account": "yes" if old.freeze.one_request_per_account else "no",
        "lasts_minutes": old.freeze.lasts_minutes or "permanent",
        "confirming_needs_police_report_above": to_confirm.get(Evidence.POLICE_REPORT, "never"),
        "night_channel": f"{desk.starts:%H:%M}-{desk.ends:%H:%M}" if desk else "none",
    }
    return "\n".join(f"{name}: {value}" for name, value in conditions.items())
