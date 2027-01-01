"""Sends actions to the city and learns what became of them, through outages and restarts.

Each action is a row before it is a request. Its `purpose` is unique in the case, so a case loop
can plan the same thing on every pass and it still happens once.
"""

import asyncio
import logging
from collections.abc import Callable
from datetime import datetime, timedelta
from itertools import chain, repeat

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert

from app.city.client import CityError, DidNotHappen, OutcomeUnknown
from app.city.tables import Event
from app.engine.money import Planned
from app.engine.run import Run
from app.engine.tables import Action, ActionStatus, Case
from app.engine.timeline import StepKind, add_step

log = logging.getLogger(__name__)

# Seconds between tries while a bank is down. The last value repeats until the run ends.
_RETRY_AFTER = (1, 2, 4, 6, 9)
# The city refuses these for good, so trying again is pointless.
_FINAL_ERRORS = {"RUN_FINISHED", "CASE_CLOSED"}
# The city and the bank note the time of one request separately, and a minute can turn in between.
_SAME_MOMENT = timedelta(seconds=90)


class ActionSender:
    def __init__(self, run: Run, wake_case: Callable[[int], None]) -> None:
        self._run = run
        self._db = run.services.db
        self._city = run.services.city
        self._wake_case = wake_case
        self._tasks: dict[int, asyncio.Task] = {}

    async def plan(self, case: Case, purpose: str, request: dict, *, bank: str | None, title: str, **step) -> bool:
        """Save the action and its timeline entry together, then send it. False if it was planned before."""
        async with self._db.transaction() as session:
            row = insert(Action).values(
                session_id=self._run.session_id,
                case_id=case.id,
                purpose=purpose,
                type=request["type"],
                request=request,
                bank=bank,
                status=ActionStatus.PLANNED,
                attempts=0,
                applied=False,
                planned_at=self._run.now,
            )
            action_id = await session.scalar(
                row.on_conflict_do_nothing(index_elements=["case_id", "purpose"]).returning(Action.id)
            )
            if action_id is None:
                return False
            kind = StepKind.ASKED if request["type"] == "ASK_CALLER" else StepKind.ACTION
            add_step(session, self._run, kind, title, case_id=case.id, about_bank=bank, **step)
        self._deliver_in_background(action_id)
        return True

    async def send(self, case: Case, planned: Planned) -> bool:
        return await self.plan(
            case,
            planned.purpose,
            planned.request,
            bank=planned.bank,
            title=planned.title,
            detail=planned.detail,
            evidence=planned.evidence,
            documents=planned.documents,
        )

    async def resume(self) -> None:
        """After a restart: send what was never sent, and check on what never answered."""
        unfinished = (ActionStatus.PLANNED, ActionStatus.UNCERTAIN, ActionStatus.STARTED)
        async with self._db.transaction() as session:
            ids = await session.scalars(
                select(Action.id).where(Action.session_id == self._run.session_id, Action.status.in_(unfinished))
            )
            for action_id in ids:
                self._deliver_in_background(action_id, interrupted=True)

    async def finish(self, city_action_id: str, result: dict, at: datetime) -> None:
        """Store a result. The same result can come from an event and from a lookup."""
        async with self._db.transaction() as session:
            case_id = await session.scalar(
                update(Action)
                .where(
                    Action.session_id == self._run.session_id,
                    Action.city_action_id == city_action_id,
                    Action.status != ActionStatus.DONE,
                )
                .values(status=ActionStatus.DONE, result=result, finished_at=at)
                .returning(Action.case_id)
            )
        if case_id is not None:
            self._wake_case(case_id)

    async def stop(self) -> None:
        for task in self._tasks.values():
            task.cancel()
        await asyncio.gather(*self._tasks.values(), return_exceptions=True)

    def _deliver_in_background(self, action_id: int, *, interrupted: bool = False) -> None:
        task = asyncio.create_task(self._deliver_until_done(action_id, interrupted))
        self._tasks[action_id] = task
        task.add_done_callback(lambda _: self._tasks.pop(action_id, None))

    async def _deliver_until_done(self, action_id: int, interrupted: bool) -> None:
        """Nobody else looks after this action, so a database that goes away must not end its delivery."""
        for pause in chain(_RETRY_AFTER, repeat(_RETRY_AFTER[-1])):
            if self._run.clock.now() >= self._run.ends_at:
                return
            try:
                return await self._deliver(action_id, interrupted)
            except Exception:
                log.exception("action %d could not be delivered, trying again", action_id)
            interrupted = True
            await asyncio.sleep(pause)

    async def _deliver(self, action_id: int, interrupted: bool) -> None:
        async with self._db.transaction() as session:
            action = await session.get_one(Action, action_id)
            case = await session.get_one(Case, action.case_id)
        if interrupted and action.status == ActionStatus.PLANNED:
            # We may have stopped between sending it and writing that down, so look before sending it again.
            action.status = ActionStatus.UNCERTAIN
        if action.status in (ActionStatus.PLANNED, ActionStatus.UNCERTAIN):
            await self._send_until_known(action, case)
        if action.status == ActionStatus.STARTED:
            await self._fetch_result_if_no_event_came(action)

    async def _send_until_known(self, action: Action, case: Case) -> None:
        key = f"{self._run.session_id}-{case.id}-{action.id}"
        while self._run.clock.now() < self._run.ends_at:
            if action.status == ActionStatus.UNCERTAIN and await self._adopt_if_city_has_it(action, case):
                return
            try:
                started = await self._city.start_action(self._run.run_id, case.city_case_id, action.request, key)
            except DidNotHappen as error:
                await self._bank_is_silent(action, error.code, ActionStatus.PLANNED)
            except OutcomeUnknown as error:
                await self._bank_is_silent(action, error.code, ActionStatus.UNCERTAIN)
            except CityError as error:
                if error.code not in _FINAL_ERRORS:
                    log.warning("the city refused %s: %s", action.type, error)
                await self._save(action, status=ActionStatus.FAILED, error=error.code, finished_at=self._run.now)
                self._wake_case(case.id)
                return
            else:
                await self._started(action, started["action_id"], started["ready_at"])
                return
            await asyncio.sleep(_RETRY_AFTER[min(action.attempts, len(_RETRY_AFTER)) - 1])

    async def _started(self, action: Action, city_action_id: str, ready_at: str) -> None:
        if action.bank and self._run.bank_silent_since.pop(action.bank, None):
            async with self._db.transaction() as session:
                title = f"{action.bank} is answering again"
                add_step(session, self._run, StepKind.RESULT, title, case_id=action.case_id, about_bank=action.bank)
        await self._save(
            action,
            status=ActionStatus.STARTED,
            city_action_id=city_action_id,
            ready_at=datetime.fromisoformat(ready_at),
            error=None,
        )
        # At high speed the result can arrive before we have saved the action's id.
        async with self._db.transaction() as session:
            early = await session.scalar(
                select(Event).where(
                    Event.session_id == self._run.session_id,
                    Event.kind == "ACTION_RESULT",
                    Event.payload["action_id"].astext == city_action_id,
                )
            )
        if early is not None:
            await self.finish(city_action_id, early.payload["result"], early.at)
            action.status = ActionStatus.DONE
        self._wake_case(action.case_id)

    async def _bank_is_silent(self, action: Action, code: str, status: ActionStatus) -> None:
        await self._save(action, status=status, attempts=action.attempts + 1, error=code)
        where = action.bank or "The city"
        if where in self._run.bank_silent_since:
            return
        self._run.bank_silent_since[where] = self._run.now
        what_we_do = (
            "The request did not happen, so we keep sending it."
            if status == ActionStatus.PLANNED
            else "We don't know whether the request worked, so we check before sending it again."
        )
        async with self._db.transaction() as session:
            add_step(
                session,
                self._run,
                StepKind.PROBLEM,
                f"{where} is not answering",
                f"{what_we_do} ({code})",
                case_id=action.case_id,
                about_bank=action.bank,
            )
        self._wake_case(action.case_id)

    async def _adopt_if_city_has_it(self, action: Action, case: Case) -> bool:
        """After a timeout, look for the action among those the city lists for this case."""
        try:
            state = await self._city.run(self._run.run_id)
            listed = next((c["action_ids"] for c in state["cases"] if c["case_id"] == case.city_case_id), [])
            async with self._db.transaction() as session:
                known = set(
                    await session.scalars(
                        select(Action.city_action_id).where(Action.session_id == self._run.session_id)
                    )
                )
            for city_action_id in reversed(listed):
                if city_action_id in known:
                    continue
                found = await self._city.action(self._run.run_id, city_action_id)
                if found["type"] == action.type and await self._is_same_request(action, case, found):
                    await self._started(action, city_action_id, found["ready_at"])
                    return True
        except CityError as error:
            log.info("could not check an uncertain action yet: %s", error.code)
        return False

    async def _is_same_request(self, action: Action, case: Case, found: dict) -> bool:
        """The city doesn't show what an action asked for. Only one of a type can be in doubt at a time
        unless it is a freeze request, so for those we compare the bank's own list."""
        if action.type != "REQUEST_FREEZE":
            return True
        key = f"{self._run.session_id}-{case.id}-{action.id}-list-{action.attempts}"
        started = await self._city.start_action(self._run.run_id, case.city_case_id, {"type": "LIST_REQUESTS"}, key)
        await self._sleep_until(datetime.fromisoformat(started["ready_at"]))
        listing = await self._city.action(self._run.run_id, started["action_id"])
        started_at = datetime.fromisoformat(found["started_at"])
        return any(
            (r["account_id"], r["amount"]) == (action.request["account_id"], action.request["amount"])
            and abs(datetime.fromisoformat(r["sent_at"]) - started_at) <= _SAME_MOMENT
            for r in (listing.get("result") or {}).get("requests", [])
        )

    async def _fetch_result_if_no_event_came(self, action: Action) -> None:
        """The result normally comes as an event. If it is late, we look it up."""
        await self._sleep_until(action.ready_at)
        for _ in range(5):
            await asyncio.sleep(max(2.0, self._run.clock.seconds_per_minute / 2))
            async with self._db.transaction() as session:
                status = await session.scalar(select(Action.status).where(Action.id == action.id))
            if status == ActionStatus.DONE:
                return
            try:
                found = await self._city.action(self._run.run_id, action.city_action_id)
            except CityError:
                continue
            if found["result"] is not None:
                await self.finish(action.city_action_id, found["result"], action.ready_at)
                return

    async def _sleep_until(self, city_time: datetime) -> None:
        await asyncio.sleep(max(0.0, self._run.clock.seconds_until(city_time)) + 0.3)

    async def _save(self, action: Action, **values) -> None:
        for name, value in values.items():
            setattr(action, name, value)
        async with self._db.transaction() as session:
            await session.execute(update(Action).where(Action.id == action.id).values(**values))
