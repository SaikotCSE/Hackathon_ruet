"""Cases that belong together: different victims whose money reached the same account."""

from sqlalchemy import select

from app.engine.casefile import CaseFile
from app.engine.run import Run
from app.engine.tables import Case
from app.engine.timeline import StepKind, add_step


async def other_trails(run: Run, case_id: int) -> dict[int, set[str]]:
    """Accounts reached by stolen money in this run's other theft cases."""
    async with run.services.db.transaction() as session:
        rows = await session.execute(
            select(Case.id, Case.facts).where(Case.session_id == run.session_id, Case.id != case_id)
        )
        return {other: set(facts.get("trail", [])) for other, facts in rows if facts.get("trail")}


async def link_cases(file: CaseFile) -> None:
    """Record a link on both cases, once, when their trails share an account."""
    trail = set(file.case.facts.get("trail", []))
    linked = {int(other): shared for other, shared in file.case.facts.get("linked", {}).items()}
    for other_id, other_trail in (await other_trails(file.run, file.case.id)).items():
        shared = sorted(trail & other_trail)
        if not shared or other_id in linked:
            continue
        linked[other_id] = shared
        async with file.run.services.db.transaction() as session:
            other = await session.get_one(Case, other_id, with_for_update=True)
            other.facts = {**other.facts, "linked": {**other.facts.get("linked", {}), str(file.case.id): shared}}
            for one, two in ((file.case, other), (other, file.case)):
                add_step(
                    session,
                    file.run,
                    StepKind.LINK,
                    f"Linked with case {two.city_case_id}",
                    f"Money from both thefts reached {', '.join(shared)}.",
                    case_id=one.id,
                    evidence=shared,
                )
        await file.remember(linked={str(key): value for key, value in linked.items()})
