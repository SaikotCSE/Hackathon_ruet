"""A bank replaces a document during a run. The change counts for that run only."""

from pydantic import BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.city.tables import Event
from app.engine.run import Run
from app.engine.tables import Freeze, RuleChange
from app.engine.timeline import StepKind, add_step, counted
from app.llm.gemini import Prompt
from app.llm.recorder import Subject
from app.llm.router import URGENT
from app.rules.book import base_rules, library, rule_from_change
from app.rules.model import Evidence, FreezeRule, NightDesk, Requirement, RuleBook, RuleDocument


class ChangedRule(BaseModel):
    """A flat form of a bank's freezing rule, which small models fill in reliably."""

    is_about_freezing: bool = Field(description="True if the document says how to request or confirm a freeze.")
    needs_statement: bool = Field(description="A freeze request needs the caller's statement.")
    needs_account_check: bool = Field(description="A freeze request needs an account check.")
    police_report_above: int | None = Field(
        description="A request needs a police report (GD) above this amount. 0 if always. Null if never."
    )
    approval_above: int | None = Field(description="A request needs an approval above this amount. Null if never.")
    most_in_one_request: int | None = Field(description="Largest amount in one request. Null if there is no limit.")
    only_one_request_per_account: bool
    lasts_minutes: int | None = Field(description="Minutes that a temporary freeze lasts. Null if it is permanent.")
    confirming_needs_police_report_above: int | None = Field(
        description="For a temporary freeze: amount above which confirming needs a police report. Null if never."
    )
    night_channel_from: str | None = Field(description="HH:MM from which requests need channel NIGHT, if any.")
    night_channel_until: str | None = Field(description="HH:MM until which requests need channel NIGHT, if any.")
    summary: str = Field(description="One plain English sentence: what changed, for a fraud officer.")


_READ_RULE = """You turn a bank's new document into a form. It replaces an older document, shown for comparison.
Every freeze always needs a trace, so the form doesn't ask about it.
If the new document says that something stays as before, take it from the old document.
Documents are in Bangla or English. Amounts are in Taka."""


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
    changed = await _read_rule(run, document, withdrawn)
    rule = None
    if old is not None or (changed and changed.is_about_freezing):
        rule = rule_from_change(document, withdrawn, old, _freeze_rule(changed))
        if changed and changed.night_channel_from and changed.night_channel_until:
            desk = {"starts": changed.night_channel_from, "ends": changed.night_channel_until}
            rule = rule.model_copy(update={"night_desk": NightDesk.model_validate(desk)})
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


async def _read_rule(run: Run, document: dict, withdrawn: str) -> ChangedRule | None:
    old_text = next((doc.text for doc in library() if doc.id == withdrawn), "(not available)")
    pdfs = ()
    if document["attachment"]:
        pdfs = (await run.services.city.file(document["attachment"]["url"], run.run_id),)
    new_text = document["body"] or "See the attached PDF."
    content = f"OLD DOCUMENT {withdrawn}\n{old_text}\n\nNEW DOCUMENT {document['id']}\n{new_text}"
    prompt = Prompt(instructions=_READ_RULE, content=content, pdfs=pdfs)
    return await run.services.llm.ask(
        "read rule change", prompt, ChangedRule, URGENT, Subject(run.session_id), is_decision=True
    )


def _freeze_rule(changed: ChangedRule | None) -> FreezeRule | None:
    if changed is None or not changed.is_about_freezing:
        return None
    needs = [Requirement(evidence=Evidence.TRACE)]
    if changed.needs_account_check:
        needs.append(Requirement(evidence=Evidence.ACCOUNT_CHECK))
    if changed.needs_statement:
        needs.append(Requirement(evidence=Evidence.STATEMENT))
    needs += _above(Evidence.POLICE_REPORT, changed.police_report_above)
    needs += _above(Evidence.APPROVAL, changed.approval_above)
    confirm = []
    if changed.lasts_minutes:
        report = _above(Evidence.POLICE_REPORT, changed.confirming_needs_police_report_above)
        confirm = [Requirement(evidence=Evidence.TRACE), *report]
    return FreezeRule(
        lasts_minutes=changed.lasts_minutes,
        needs=needs,
        confirm_needs=confirm,
        max_per_request=changed.most_in_one_request,
        one_request_per_account=changed.only_one_request_per_account,
        renewable=bool(changed.lasts_minutes),
    )


def _above(evidence: Evidence, amount: int | None) -> list[Requirement]:
    return [] if amount is None else [Requirement(evidence=evidence, above=amount or None)]
