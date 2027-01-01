"""The bank documents that the AI works from. Banks can read them here, but not change them."""

from datetime import date

from fastapi import APIRouter
from sqlalchemy import select

from app.city.tables import RunSession
from app.engine.rule_changes import rules_with_changes
from app.engine.tables import RuleChange
from app.portal.access import Db, Officer
from app.rules.book import CITY_OFFICE, LibraryDocument, documents_in_force, library
from app.rules.model import Evidence, FreezeRule, Requirement, RuleDocument

router = APIRouter(prefix="/api/bank/documents", tags=["documents"])

_PROOF = {
    Evidence.TRACE: "a trace",
    Evidence.ACCOUNT_CHECK: "an account check",
    Evidence.STATEMENT: "the caller's statement",
    Evidence.POLICE_REPORT: "a police report",
    Evidence.APPROVAL: "an approval",
}


@router.get("")
async def list_documents(officer: Officer, db: Db, run: int | None = None) -> list[dict]:
    """The bank's own documents and the City Banking Office's, with what the AI took from each."""
    async with db.transaction() as session:
        played = await session.get(RunSession, run) if run else None
        rules, withdrawn = await rules_with_changes(session, run or 0)
        changes = list(
            await session.scalars(
                select(RuleChange).where(RuleChange.session_id == (run or 0), RuleChange.bank == officer.bank_id)
            )
        )
    today = played.starts_at.date() if played and played.starts_at else date.today()
    in_force = {doc.id for doc in documents_in_force(officer.bank_id, today, withdrawn)}
    rule_of = {doc.id: doc for doc in rules.documents}
    rows = [
        _view(doc, _status(doc, in_force, today), rule_of.get(doc.id))
        for doc in library()
        if doc.issuer in (officer.bank_id, CITY_OFFICE)
    ]
    rows += [
        _view(_arrived_mid_run(change), "changed in this run", rule_of.get(change.document["id"])) for change in changes
    ]
    order = {"changed in this run": 0, "in force": 1, "not in force yet": 2, "replaced": 3}
    return sorted(rows, key=lambda row: (order[row["status"]], not row["used_for"], row["id"]))


def _status(doc: LibraryDocument, in_force: set[str], today: date) -> str:
    if doc.id in in_force:
        return "in force"
    return "not in force yet" if doc.effective > today else "replaced"


def _arrived_mid_run(change: RuleChange) -> LibraryDocument:
    document = change.document
    return LibraryDocument(
        id=document["id"],
        issuer=document["issuer"],
        title=document["title"],
        issued=document["issued"][:10],
        effective=document["effective"][:10],
        replaces=change.withdrawn,
        is_pdf=document["body"] is None,
        text=document["body"] or "This document arrived as a PDF.",
    )


def _view(doc: LibraryDocument, status: str, rule: RuleDocument | None) -> dict:
    return {
        "id": doc.id,
        "issuer": doc.issuer,
        "title": doc.title,
        "issued": doc.issued,
        "effective": doc.effective,
        "replaces": doc.replaces,
        "status": status,
        "text": doc.text,
        "used_for": _in_words(rule) if rule and status != "replaced" else [],
    }


def _in_words(rule: RuleDocument) -> list[str]:
    """How the AI applies this document, so an officer can check it against the text."""
    lines = _freeze_in_words(rule.freeze) if rule.freeze else []
    if rule.release_needs:
        lines.append("Releasing needs " + _join([_PROOF[proof] for proof in rule.release_needs]) + ".")
    if rule.night_desk:
        desk = rule.night_desk
        lines.append(f"From {desk.starts:%H:%M} to {desk.ends:%H:%M}, requests go through the night channel.")
    for usual in rule.ordinary_activity:
        until = f", until {usual.until:%d %B %Y}" if usual.until else ""
        kind = usual.account_type.lower()
        lines.append(f"A {kind} account usually gets up to {usual.monthly_received:,} Tk a month{until}.")
    return lines


def _freeze_in_words(rule: FreezeRule) -> list[str]:
    lasts = f"A freeze lasts {rule.lasts_minutes} minutes" if rule.is_temporary else "A freeze is permanent at once"
    lines = [f"{lasts} and needs {_proof_in_words(rule.needs)}."]
    if rule.confirm_needs:
        lines.append(f"Making it permanent needs {_proof_in_words(rule.confirm_needs)}.")
    if rule.renewable:
        lines.append("Asking again renews it.")
    if rule.max_total:
        lines.append(f"It can't be used above {rule.max_total:,} Tk.")
    if rule.max_per_request:
        lines.append(f"One request covers at most {rule.max_per_request:,} Tk.")
    if rule.one_request_per_account:
        lines.append("The bank takes one request per account in a case.")
    return lines


def _proof_in_words(needs: list[Requirement]) -> str:
    return _join([_PROOF[n.evidence] + (f" above {n.above:,} Tk" if n.above else "") for n in needs])


def _join(words: list[str]) -> str:
    return " and ".join([", ".join(words[:-1]), words[-1]] if len(words) > 1 else words)
