"""For the company that runs the service: banks, health, failures, cost and restarts."""

import asyncio
import logging
import os
import signal
from collections import defaultdict
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel
from sqlalchemy import func, select, update

from app.city.client import CityClient, CityError
from app.city.tables import RunSession, RunStatus
from app.db import utc_now
from app.engine.run import Services
from app.engine.tables import Action, ActionStatus, Case, Freeze, LlmCall, Message, Step
from app.engine.timeline import StepKind
from app.portal.access import Admin, Config, Db
from app.portal.case_routes import server_name
from app.portal.tables import Bank, BankStatus, Role, User

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/admin", tags=["administration"])

STARTED_AT = utc_now()
_ANSWERED = "ok"


class NewStatus(BaseModel):
    status: Literal["approved", "suspended"]


@router.get("/banks")
async def list_banks(_: Admin, db: Db) -> list[dict]:
    async with db.transaction() as session:
        banks = list(await session.scalars(select(Bank).order_by(Bank.name)))
        officers = defaultdict(list)
        for user in await session.scalars(select(User).where(User.role == Role.OFFICER).order_by(User.id)):
            officers[user.bank_id].append(
                {"id": user.id, "email": user.email, "approved_at": user.approved_at, "signed_up_at": user.created_at}
            )
    return [
        {
            "id": bank.id,
            "name": bank.name,
            "status": bank.status,
            "status_changed_at": bank.status_changed_at,
            "officers": officers[bank.id],
        }
        for bank in banks
    ]


@router.put("/banks/{bank_id}/status", status_code=status.HTTP_204_NO_CONTENT)
async def set_bank_status(bank_id: str, new: NewStatus, _: Admin, db: Db) -> None:
    """Opens or closes a bank's portal. The AI handles the bank's cases either way.

    Approving a bank for the first time also approves the officers who were waiting for it.
    """
    async with db.transaction() as session:
        bank = await session.get(Bank, bank_id, with_for_update=True)
        if bank is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "There is no such bank.")
        if new.status == BankStatus.APPROVED and bank.status != BankStatus.SUSPENDED:
            waiting = update(User).where(User.bank_id == bank_id, User.approved_at.is_(None))
            await session.execute(waiting.values(approved_at=utc_now()))
        bank.status, bank.status_changed_at = new.status, utc_now()


@router.put("/officers/{user_id}/approval", status_code=status.HTTP_204_NO_CONTENT)
async def approve_officer(user_id: int, _: Admin, db: Db) -> None:
    async with db.transaction() as session:
        officer = await session.get(User, user_id)
        if officer is None or officer.role != Role.OFFICER:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "There is no such officer.")
        officer.approved_at = officer.approved_at or utc_now()


@router.get("/service")
async def read_service(_: Admin, db: Db, settings: Config) -> dict:
    """What is running right now, and what it has cost since the first day."""
    async with db.transaction() as session:
        live = list(await session.scalars(select(RunSession.run_id).where(RunSession.status != RunStatus.ENDED)))
        total = await session.scalar(select(func.coalesce(func.sum(LlmCall.cost_usd), 0)))
    return {
        "commit": settings.render_git_commit,
        "started_at": STARTED_AT,
        "memory_mb": _memory_mb(),
        "city": server_name(settings.city_url),
        "live_runs": live,
        "total_cost_usd": total,
    }


@router.get("/runs/{run_id}")
async def read_run(run_id: int, _: Admin, db: Db) -> dict:
    """Activity of every bank in one run, what failed, and what the language models cost."""
    async with db.transaction() as session:
        banks = {bank.id: _no_activity(bank) for bank in await session.scalars(select(Bank).order_by(Bank.name))}
        for bank, count, answered in await session.execute(
            select(Message.bank, func.count(), func.count(Message.replied_at))
            .where(Message.session_id == run_id)
            .group_by(Message.bank)
        ):
            banks[bank] |= {"messages": count, "answered": answered}
        for bank, count, closed in await session.execute(
            select(Case.bank, func.count(), func.count(Case.closed_at))
            .where(Case.session_id == run_id)
            .group_by(Case.bank)
        ):
            banks[bank] |= {"cases": count, "closed": closed}
        live = Freeze.status.in_(("ACTIVE", "STARTING", "UNDER_REVIEW"))
        for bank, count, amount in await session.execute(
            select(Freeze.bank, func.count(), func.sum(Freeze.amount))
            .where(Freeze.session_id == run_id, live, Freeze.earlier_shift.is_(False))
            .group_by(Freeze.bank)
        ):
            banks[bank] |= {"freezes": count, "frozen": amount}
        problems = await _problems(session, run_id)
        calls = await session.execute(
            select(
                LlmCall.model,
                LlmCall.purpose,
                func.count(),
                func.count().filter(LlmCall.outcome == _ANSWERED),
                func.sum(LlmCall.cost_usd),
                func.avg(LlmCall.seconds).filter(LlmCall.outcome == _ANSWERED),
            )
            .where(LlmCall.session_id == run_id)
            .group_by(LlmCall.model, LlmCall.purpose)
            .order_by(func.sum(LlmCall.cost_usd).desc())
        )
        llm = [
            {"model": m, "purpose": p, "calls": n, "answered": ok, "cost_usd": cost, "seconds": seconds}
            for m, p, n, ok, cost, seconds in calls
        ]
    for problem in problems:
        if problem["bank"] in banks:
            banks[problem["bank"]]["problems"] += 1
    return {
        "banks": list(banks.values()),
        "problems": problems,
        "llm": llm,
        "cost_usd": sum(row["cost_usd"] for row in llm),
    }


def _no_activity(bank: Bank) -> dict:
    counts = dict.fromkeys(("messages", "answered", "cases", "closed", "freezes", "frozen", "problems"), 0)
    return {"id": bank.id, "name": bank.name, "status": bank.status} | counts


async def _problems(session, run_id: int) -> list[dict]:
    """Outages and work we couldn't finish, and every request that a bank refused. Newest first."""
    rows: list[tuple[datetime, dict]] = []
    cases = await session.scalars(select(Case).where(Case.session_id == run_id))
    numbers = {case.id: case.city_case_id for case in cases}

    def add(at: datetime, bank: str | None, case_id: int | None, what: str, why: str) -> None:
        rows.append((at, {"bank": bank, "case_id": case_id, "what": what, "why": why}))

    for step in await session.scalars(select(Step).where(Step.session_id == run_id, Step.kind == StepKind.PROBLEM)):
        add(step.at, step.about_bank, step.case_id, step.title, step.detail)
    refused = Action.result["status"].astext.in_(("REJECTED", "REFUSED"))
    failed = Action.status == ActionStatus.FAILED
    for action in await session.scalars(select(Action).where(Action.session_id == run_id, refused | failed)):
        reason = (action.result or {}).get("reason") or action.error or "no reason given"
        what = f"{action.type.replace('_', ' ').capitalize()} was refused"
        add(action.finished_at, action.bank, action.case_id, what, reason)
    rows.sort(key=lambda row: row[0], reverse=True)
    return [row | {"at": at, "city_case_id": numbers.get(row["case_id"])} for at, row in rows]


@router.post("/connection-check")
async def check_connections(_: Admin, request: Request) -> list[dict]:
    """Asks the city and every Gemini key for something tiny, with the settings this process runs with."""
    services: Services = request.app.state.services
    city, keys = await asyncio.gather(_check_city(services.city), services.llm.check_keys())
    return [city] + [
        {"name": f"Gemini key {number}", "works": error is None, "detail": str(error) if error else "answers"}
        for number, error in enumerate(keys, start=1)
    ]


async def _check_city(city: CityClient) -> dict:
    try:
        works, detail = True, f"{await city.count_documents()} bank documents"
    except CityError as error:
        works, detail = False, error.code
    except (ValueError, KeyError):
        works, detail = False, "not the city's API"
    return {"name": server_name(city.url), "works": works, "detail": detail}


@router.post("/restart", status_code=status.HTTP_202_ACCEPTED)
async def restart(viewer: Admin, request: Request) -> dict[str, str]:
    """Stops this process. Render starts a new one, which continues every open case from the database."""
    log.warning("the administrator asked for a restart")
    loop = asyncio.get_running_loop()
    loop.call_later(0.5, os.kill, os.getpid(), signal.SIGTERM)
    return {"status": "restarting"}


def _memory_mb() -> int:
    with open("/proc/self/status") as status_file:
        resident = next(line for line in status_file if line.startswith("VmRSS"))
    return int(resident.split()[1]) // 1024
