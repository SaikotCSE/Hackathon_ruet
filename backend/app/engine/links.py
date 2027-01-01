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
    linked = file.case.facts.get("linked", {})
    for other_id, other_trail in (await other_trails(file.run, file.case.id)).items():
        shared = sorted(trail & other_trail)
        if shared and str(other_id) not in linked:
            await _link(file.run, file.case.id, other_id, shared)


async def _link(run: Run, case_id: int, other_id: int, shared: list[str]) -> None:
    async with run.services.db.transaction() as session:
        # Both cases can find the link at the same moment. The locks make the second one wait and see the first.
        pair = select(Case).where(Case.id.in_((case_id, other_id))).order_by(Case.id).with_for_update()
        one, two = await session.scalars(pair)
        if str(two.id) in one.facts.get("linked", {}):
            return
        for case, other in ((one, two), (two, one)):
            case.facts = {**case.facts, "linked": {**case.facts.get("linked", {}), str(other.id): shared}}
            add_step(
                session,
                run,
                StepKind.LINK,
                f"Linked with case {other.city_case_id}",
                f"Money from both thefts reached {', '.join(shared)}.",
                case_id=case.id,
                evidence=shared,
            )
