"""An officer says that a decision was wrong, and why. Later similar cases take it into account."""

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.city.tables import RunSession
from app.engine.tables import Case, CaseKind, Correction, Freeze
from app.portal.access import Db, Officer
from app.portal.case_routes import server_name
from app.portal.visibility import place_of

router = APIRouter(prefix="/api/bank", tags=["corrections"])


class Objection(BaseModel):
    why: str = Field(min_length=10, max_length=500)


@router.post("/cases/{case_id}/corrections", status_code=status.HTTP_201_CREATED)
async def correct_decision(case_id: int, objection: Objection, officer: Officer, db: Db) -> dict:
    async with db.transaction() as session:
        case = await session.get(Case, case_id)
        freezes = list(await session.scalars(select(Freeze).where(Freeze.case_id == case_id)))
        if case is None or place_of(officer, case, freezes) is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "There is no such case.")
        should_be = opposite_decision(case)
        if should_be is None:
            raise HTTPException(status.HTTP_409_CONFLICT, "This case has no decision that can be corrected.")
        correction = Correction(
            bank_id=officer.bank_id,
            case_id=case_id,
            officer_id=officer.user_id,
            verdict=should_be,
            lesson=objection.why.strip(),
            features={"payments": case.facts.get("features", [])},
        )
        session.add(correction)
        await session.flush()
        return {"id": correction.id, "should_be": should_be}


def opposite_decision(case: Case) -> str | None:
    """What the decision should have been, if the one we made was wrong."""
    if case.kind == CaseKind.RELEASE and "release" in case.facts:
        return "keep_frozen" if case.facts["release"]["release"] else "release"
    verdicts = {verdict["verdict"] for verdict in case.facts.get("verdicts", {}).values()}
    if case.kind != CaseKind.THEFT or not verdicts - {"open"}:
        return None
    return "not_theft" if "theft" in verdicts else "theft"


@router.get("/corrections")
async def list_corrections(officer: Officer, db: Db) -> list[dict]:
    async with db.transaction() as session:
        rows = await session.execute(
            select(Correction, Case, RunSession)
            .join(Case, Case.id == Correction.case_id)
            .join(RunSession, RunSession.id == Case.session_id)
            .where(Correction.bank_id == officer.bank_id)
            .order_by(Correction.id.desc())
        )
        return [
            {
                "id": correction.id,
                "case_id": case.id,
                "city_case_id": case.city_case_id,
                "run": f"{server_name(run.server)} {run.run_id}",
                "should_be": correction.verdict,
                "why": correction.lesson,
                "at": correction.created_at,
            }
            for correction, case, run in rows
        ]


@router.delete("/corrections/{correction_id}", status_code=status.HTTP_204_NO_CONTENT)
async def withdraw_correction(correction_id: int, officer: Officer, db: Db) -> None:
    async with db.transaction() as session:
        correction = await session.get(Correction, correction_id)
        if correction is None or correction.bank_id != officer.bank_id:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "There is no such correction.")
        await session.delete(correction)
