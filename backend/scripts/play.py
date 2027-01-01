"""Plays problems on the Test Runner and reports whether we finished the work.

python scripts/play.py D1 D2 --speed 3             two runs at a time, one line per finding
python scripts/play.py test-1 --speed 9 --timeline  with every step of every case
python scripts/play.py R-7                         reports on a run that was played before
"""

import argparse
import asyncio
import sys
from pathlib import Path

import httpx
from sqlalchemy import func, select

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.city.tables import Event, RunSession, RunStatus  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.db import Database  # noqa: E402
from app.engine.tables import Action, Case, Freeze, LlmCall, Message, Step  # noqa: E402


async def play(problem: str, speed: int, url: str, city: httpx.AsyncClient, db: Database, timeline: bool) -> None:
    body = {"problem": problem, "team_url": url, "seconds_per_minute": speed}
    started = await city.post("/v1/runs", json=body)
    if started.is_error:
        print(f"{problem}: {started.json().get('message')}")
        return
    run_id = started.json()["run_id"]
    while (await city.get(f"/v1/runs/{run_id}")).json().get("status") != "ENDED":  # noqa: ASYNC110
        await asyncio.sleep(1)
    await asyncio.sleep(2)
    await report(problem, run_id, db, timeline)


async def report(problem: str, run_id: str, db: Database, timeline: bool) -> None:
    async with db.transaction() as s:
        query = select(RunSession).where(RunSession.run_id == run_id).order_by(RunSession.id.desc()).limit(1)
        run = await s.scalar(query)
        if run is None:
            print(f"{problem} {run_id}: we received nothing")
            return
        cases = list(await s.scalars(select(Case).where(Case.session_id == run.id).order_by(Case.id)))
        messages = list(await s.scalars(select(Message).where(Message.session_id == run.id).order_by(Message.id)))
        cost = await s.scalar(select(func.sum(LlmCall.cost_usd)).where(LlmCall.session_id == run.id)) or 0
        calls = await s.scalar(select(func.count()).where(LlmCall.session_id == run.id))
        events = await s.scalar(select(func.count()).where(Event.session_id == run.id))
        lines = [f"\n===== {problem} {run_id} (session {run.id}): {events} events, {calls} LLM calls, ${cost:.5f}"]
        if run.status != RunStatus.ENDED:
            lines.append(f"  !! status is {run.status}")
        for message in messages:
            if message.replied_at is None:
                lines.append(f"  !! {message.message_id} was never answered")
            if message.case_id is None:
                lines.append(f"  {message.message_id} [{(message.reading or {}).get('topic')}]: {message.reply}")
        for case in cases:
            outcome = (case.outcome or "!! STILL OPEN").upper()
            lines.append(
                f"  {case.city_case_id} {case.kind} {case.bank} {case.opened_at:%H:%M}: {outcome} | {case.summary}"
            )
            if case.unsure:
                lines.append(f"     unsure: {case.unsure}")
            freezes = await s.scalars(select(Freeze).where(Freeze.case_id == case.id))
            for freeze in freezes:
                undecided = "!! " if freeze.kind == "TEMPORARY" and freeze.status == "ACTIVE" else ""
                state = f"{freeze.basis} {freeze.kind} {freeze.status}"
                lines.append(f"     {undecided}{freeze.freeze_id} {freeze.account_id} {freeze.amount} {state}")
            for action in await s.scalars(select(Action).where(Action.case_id == case.id).order_by(Action.id)):
                if action.error or (action.result or {}).get("status") in ("REJECTED", "REFUSED"):
                    lines.append(f"     ?? {action.purpose}: {action.status} {action.error or action.result}")
            if timeline:
                for step in await s.scalars(select(Step).where(Step.case_id == case.id).order_by(Step.id)):
                    lines.append(f"     {step.at:%H:%M} {step.kind:9} {step.title}")
                    lines += [f"                     {line}" for line in step.detail.splitlines()]
                    if step.unsure:
                        lines.append(f"                     (unsure: {step.unsure})")
            lines.append(f"     to caller: {case.message_to_caller}")
            lines.append(f"     to bank: {case.report_to_bank}")
        print("\n".join(lines), flush=True)


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("problems", nargs="+")
    parser.add_argument("--speed", type=int, default=3, help="real seconds for one city minute; judging uses 9")
    parser.add_argument("--url", default="http://host.docker.internal:8000/events")
    parser.add_argument("--timeline", action="store_true")
    options = parser.parse_args()
    settings = get_settings()
    db = Database(settings.database_url)
    two_at_a_time = asyncio.Semaphore(2)
    headers = {"Authorization": f"Bearer {settings.city_key}"}
    async with httpx.AsyncClient(base_url=settings.city_url, headers=headers, timeout=15) as city:

        async def one(problem: str) -> None:
            if problem.startswith("R-"):
                return await report("", problem, db, options.timeline)
            async with two_at_a_time:
                await play(problem, options.speed, options.url, city, db, options.timeline)

        await asyncio.gather(*(one(problem) for problem in options.problems))
    await db.close()


if __name__ == "__main__":
    asyncio.run(main())
