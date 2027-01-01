"""Officers' corrections: what one wrong decision teaches about the next similar one.

A correction asks for a second look at similar cases. It can't skip a check: a freeze still needs
records that support it, and the decision always says which correction was used.
"""

from sqlalchemy import select

from app.engine.reading import Story
from app.engine.run import Run
from app.engine.signs import AccountCheck
from app.engine.tables import Case, CaseKind, Correction
from app.engine.trace import Payment

_SHARED_SIGNS = 0.5
_THEFT_STORIES = (Story.UNAUTHORISED, Story.TRICKED)


def theft_features(check: AccountCheck, dealings: list[Payment], story: Story) -> dict:
    """What makes two reports alike. No names, numbers or amounts, so a lesson never targets one person."""
    return {
        "receiver": check.nature,
        "knew_receiver": bool(dealings),
        # A model calls the same words "tricked" in one run and "not by me" in the next. Both are theft.
        "story": "THEFT" if story in _THEFT_STORIES else story,
        "signs": sorted({sign.code for sign in check.signs}),
    }


def release_features(regular: bool, business: bool, reported_stolen: bool) -> dict:
    return {"regular_sender": regular, "business": business, "reported_stolen": reported_stolen}


def is_similar(one: dict, other: dict) -> bool:
    """The same circumstances, and at least half of the account's signs in common."""
    if {k: v for k, v in one.items() if k != "signs"} != {k: v for k, v in other.items() if k != "signs"}:
        return False
    signs, others = set(one.get("signs", [])), set(other.get("signs", []))
    return not signs | others or len(signs & others) / len(signs | others) >= _SHARED_SIGNS


async def find_lessons(run: Run, case: Case, kind: CaseKind, banks: set[str], features: dict) -> list[Correction]:
    """Corrections that officers of these banks made in similar cases, the newest first."""
    async with run.services.db.transaction() as session:
        rows = await session.scalars(
            select(Correction)
            .join(Case, Case.id == Correction.case_id)
            .where(Correction.bank_id.in_(banks), Correction.case_id != case.id, Case.kind == kind)
            .order_by(Correction.id.desc())
        )
        return [row for row in rows if any(is_similar(features, known) for known in row.features["payments"])][:3]


def opposite_decision(case: Case) -> str | None:
    """What the decision should have been, if the one we made was wrong."""
    if case.kind == CaseKind.RELEASE and "release" in case.facts:
        return "keep_frozen" if case.facts["release"]["release"] else "release"
    verdicts = {verdict["verdict"] for verdict in case.facts.get("verdicts", {}).values()}
    if case.kind != CaseKind.THEFT or not verdicts - {"open"}:
        return None
    return "not_theft" if "theft" in verdicts else "theft"
