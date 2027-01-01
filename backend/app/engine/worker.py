"""Runs the work of every live run: events in order, and one loop for each open case.

All state is in the database. Stopping the process at any point loses nothing, because a new
worker reads the unprocessed events and the open cases, and carries on.
"""

import asyncio
import logging
from datetime import datetime

from sqlalchemy import select, update
from sqlalchemy.exc import InterfaceError, OperationalError

from app.city.client import CityClient, CityError
from app.city.clock import CityClock
from app.city.inbox import Inbox
from app.city.records import Records
from app.city.tables import Event, RunSession, RunStatus
from app.db import utc_now
from app.engine.actions import ActionSender
from app.engine.casefile import CaseFile
from app.engine.closing import close_unfinished
from app.engine.identity import AccessCase
from app.engine.intake import Intake
from app.engine.release import ReleaseCase
from app.engine.results import apply_result, apply_update
from app.engine.rule_changes import apply_rule_change, rules_with_changes
from app.engine.run import Run, Services
from app.engine.tables import Action, Case, CaseKind, Freeze, Message
from app.engine.theft import TheftCase
from app.engine.timeline import StepKind, add_step

log = logging.getLogger(__name__)

_CATCH_UP_SECONDS = 20
_RETRY_SECONDS = 3
# After this many failures in a row we stop hoping and take the last resort.
_TRIES = 4
_LOOPS = {CaseKind.THEFT: TheftCase, CaseKind.RELEASE: ReleaseCase, CaseKind.ACCESS: AccessCase}


class Engine:
    """Starts a worker for each live run, also for the ones a restart interrupted."""

    def __init__(self, services: Services) -> None:
        self._services = services
        self._workers: dict[int, RunWorker] = {}
        self.inbox = Inbox(services.db, services.city.url, self.wake)

    def wake(self, session_id: int) -> None:
        worker = self._workers.get(session_id)
        if worker is None or worker.finished:
            worker = self._workers[session_id] = RunWorker(session_id, self._services, self.inbox)
            worker.start()
        worker.wake()

    async def resume(self) -> None:
        """Called at startup. The server's address keeps old runs of another server asleep."""
        async with self._services.db.transaction() as session:
            unfinished = await session.scalars(
                select(RunSession.id).where(
                    RunSession.server == self._services.city.url, RunSession.status != RunStatus.ENDED
                )
            )
            for session_id in unfinished:
                log.info("resuming run session %d", session_id)
                self.wake(session_id)

    async def stop(self) -> None:
        await asyncio.gather(*(worker.stop() for worker in self._workers.values()))


class RunWorker:
    def __init__(self, session_id: int, services: Services, inbox: Inbox) -> None:
        self._session_id = session_id
        self._services = services
        self._db = services.db
        self._city: CityClient = services.city
        self._inbox = inbox
        self._new_events = asyncio.Event()
        self._main: asyncio.Task | None = None
        self._run: Run | None = None
        self._sender: ActionSender | None = None
        self._intake: Intake | None = None
        self._loops: dict[int, asyncio.Task] = {}
        self._case_wakes: dict[int, asyncio.Event] = {}
        self._messages: dict[int, asyncio.Task] = {}

    @property
    def finished(self) -> bool:
        return self._main is not None and self._main.done()

    def start(self) -> None:
        self._main = asyncio.create_task(self._work())

    def wake(self) -> None:
        self._new_events.set()

    async def stop(self) -> None:
        tasks = [self._main, *self._loops.values(), *self._messages.values()]
        for task in tasks:
            if task:
                task.cancel()
        await asyncio.gather(*(task for task in tasks if task), return_exceptions=True)
        if self._sender:
            await self._sender.stop()

    # Events

    async def _work(self) -> None:
        await self._catch_up()
        while True:
            self._new_events.clear()
            try:
                if await self._process_events() == RunStatus.ENDED:
                    await self._finish()
                    return
            except Exception:
                log.exception("run session %d: could not process events, trying again", self._session_id)
                await asyncio.sleep(_RETRY_SECONDS)
                continue
            try:
                await asyncio.wait_for(self._new_events.wait(), timeout=_CATCH_UP_SECONDS)
            except TimeoutError:
                await self._catch_up()

    async def _catch_up(self) -> None:
        """Fetch events that never reached us, and set the clock by the city's own."""
        try:
            async with self._db.transaction() as session:
                run = await session.get_one(RunSession, self._session_id)
                seen = set(await session.scalars(select(Event.n).where(Event.session_id == run.id)))
            events = await self._city.events_after(run.run_id, 0)
            missed = [event for event in events if event["n"] not in seen]
            if any(run.bank_tokens.get(e["bank"], e["token"]) != e["token"] for e in events if "token" in e):
                # The name belongs to another run now. Its first event makes the inbox end this one.
                missed = events
            for event in missed:
                await self._inbox.store(event)
            if missed:
                log.info("run session %d: fetched %d missed events", self._session_id, len(missed))
            state = await self._city.run(run.run_id)
            if state["status"] == "RUNNING":
                await self._set_clock(datetime.fromisoformat(state["at"]))
            elif state["status"] == "ENDED" and not missed:
                await self._mark_ended()
        except CityError as error:
            log.warning("run session %d: could not catch up: %s", self._session_id, error.code)
            if error.code in ("RUN_NOT_FOUND", "MISSING_KEY", "WRONG_KEY"):
                await self._mark_ended()

    async def _set_clock(self, city_now: datetime) -> None:
        """Only a real difference matters: the city reports whole minutes."""
        if self._run is None or abs((city_now - self._run.clock.now()).total_seconds()) < 90:
            return
        self._run.clock = CityClock(city_now, utc_now(), self._run.clock.seconds_per_minute)
        async with self._db.transaction() as session:
            values = {"clock_city": self._run.clock.city, "clock_real": self._run.clock.real}
            await session.execute(update(RunSession).where(RunSession.id == self._session_id).values(**values))

    async def _process_events(self) -> str:
        """Handle every stored event once, in the city's order, for as long as the run lasts."""
        while True:
            async with self._db.transaction() as session:
                run = await session.get_one(RunSession, self._session_id)
                waiting = list(
                    await session.scalars(
                        select(Event)
                        .where(Event.session_id == self._session_id, Event.processed_at.is_(None))
                        .order_by(Event.n)
                    )
                )
            if self._run is None and run.clock_city is not None:
                await self._go_live(run)
            if not waiting or run.status == RunStatus.ENDED:
                return run.status
            for event in waiting:
                await self._handle_or_give_up(event, run)
                async with self._db.transaction() as session:
                    done = update(Event).where(Event.id == event.id).values(processed_at=utc_now())
                    await session.execute(done)

    async def _handle_or_give_up(self, event: Event, run: RunSession) -> None:
        """One event that we can't handle must not hold up all the events behind it."""
        for _ in range(_TRIES):
            try:
                return await self._handle(event, run)
            except Exception as error:
                if _is_out_of_reach(error):
                    raise
                _log_problem(f"event {event.n} ({event.kind})", error)
                await asyncio.sleep(_RETRY_SECONDS)
        if self._run is None:
            return
        async with self._db.transaction() as session:
            title = f"We couldn't handle event {event.n} ({event.kind.replace('_', ' ').lower()})"
            add_step(session, self._run, StepKind.PROBLEM, title, f"{_TRIES} tries failed, so we went on without it.")

    async def _handle(self, event: Event, run: RunSession) -> None:
        payload = event.payload
        match event.kind:
            case "BANK_JOINED":
                await self._connect(run.run_id, payload)
            case "RUN_STARTED":
                await self._start_clock(event)
            case "RUN_ENDED":
                await self._mark_ended()
            case "MESSAGE":
                await self._take_message(event)
            case "ACTION_RESULT":
                await self._sender.finish(payload["action_id"], payload["result"], event.at)
            case "CALLER_UPDATE":
                self._wake_case(await apply_update(self._run, payload, event.at))
            case "TRANSFER_SEEN":
                self._run.records.forget(payload["account_id"])
                self._wake_all_cases()
            case "FREEZE_LAPSED":
                self._wake_case(await self._freeze_lapsed(payload, event.at))
            case "RULE_CHANGE":
                await apply_rule_change(self._run, event)
                self._wake_all_cases()
            case _:
                log.warning("unknown event kind %s", event.kind)

    async def _connect(self, run_id: str, payload: dict) -> None:
        try:
            await self._city.connect_bank(run_id, payload["bank"], payload["token"])
        except CityError as error:
            if error.code != "RUN_FINISHED":
                raise
        log.info("run %s: connected %s", run_id, payload["bank"])

    async def _start_clock(self, event: Event) -> None:
        payload = event.payload
        async with self._db.transaction() as session:
            run = await session.get_one(RunSession, self._session_id)
            run.status = RunStatus.RUNNING
            run.starts_at = datetime.fromisoformat(payload["starts_at"])
            run.ends_at = datetime.fromisoformat(payload["ends_at"])
            run.seconds_per_minute = payload["seconds_per_minute"]
            run.clock_city, run.clock_real = event.at, event.received_at
        if self._run is None:
            await self._go_live(run)

    async def _mark_ended(self) -> None:
        async with self._db.transaction() as session:
            ended = update(RunSession).where(RunSession.id == self._session_id).values(status=RunStatus.ENDED)
            await session.execute(ended)

    async def _freeze_lapsed(self, payload: dict, at: datetime) -> int | None:
        async with self._db.transaction() as session:
            freeze = await session.scalar(
                select(Freeze).where(Freeze.session_id == self._session_id, Freeze.freeze_id == payload["freeze_id"])
            )
            if freeze is None:
                return None
            freeze.status, freeze.ended_at = "LAPSED", at
            add_step(
                session,
                self._run,
                StepKind.RESULT,
                f"The temporary freeze on {freeze.account_id} ended",
                "Nobody could confirm it in time, so the money is free again.",
                case_id=freeze.case_id,
                evidence=(freeze.account_id,),
                about_bank=freeze.bank,
            )
        self._run.records.forget(payload["account_id"])
        return freeze.case_id

    # Cases

    async def _go_live(self, run: RunSession) -> None:
        """Everything that needs the clock: messages, cases and actions, new or left from before."""
        async with self._db.transaction() as session:
            rules, withdrawn = await rules_with_changes(session, run.id)
        self._run = Run(
            session_id=run.id,
            run_id=run.run_id,
            clock=run.clock,
            starts_at=run.starts_at,
            ends_at=run.ends_at,
            connected_banks=frozenset(run.connected_banks),
            services=self._services,
            records=Records(self._city, run.run_id, max_age=run.seconds_per_minute),
            rules=rules,
            withdrawn=withdrawn,
        )
        self._sender = ActionSender(self._run, self._action_finished)
        self._intake = Intake(self._run)
        if run.status == RunStatus.ENDED:
            return  # Its name may belong to another run by now, so nothing may be sent for it.
        await self._sender.resume()
        async with self._db.transaction() as session:
            open_cases = select(Case.id).where(Case.session_id == run.id, Case.closed_at.is_(None))
            for case_id in await session.scalars(open_cases):
                self._wake_case(case_id)
            unanswered = select(Message.id).where(
                Message.session_id == run.id, Message.case_id.is_(None), Message.replied_at.is_(None)
            )
            for message_row_id in await session.scalars(unanswered):
                self._handle_message(message_row_id)

    async def _take_message(self, event: Event) -> None:
        payload = event.payload
        async with self._db.transaction() as session:
            known = select(Message.id).where(
                Message.session_id == self._session_id, Message.message_id == payload["id"]
            )
            if (message_row_id := await session.scalar(known)) is None:
                message = Message(
                    session_id=self._session_id,
                    message_id=payload["id"],
                    bank=payload["bank"],
                    customer=payload["customer"],
                    text=payload["text"],
                    transfer_ref=payload["transfer_ref"],
                    attachments=payload["attachments"],
                    at=event.at,
                )
                session.add(message)
                await session.flush()
                message_row_id = message.id
        self._handle_message(message_row_id)

    def _handle_message(self, message_row_id: int) -> None:
        if message_row_id not in self._messages:
            self._messages[message_row_id] = asyncio.create_task(self._message_loop(message_row_id))

    async def _message_loop(self, message_row_id: int) -> None:
        failures = 0
        while self._run.now < self._run.ends_at:
            try:
                if failures < _TRIES:
                    self._wake_case(await self._intake.handle(message_row_id))
                else:
                    await self._intake.send_to_branch(message_row_id)
                return
            except Exception as error:
                _log_problem(f"message {message_row_id}", error)
                failures += not _is_out_of_reach(error)
                await asyncio.sleep(_RETRY_SECONDS)

    def _action_finished(self, case_id: int) -> None:
        self._wake_case(case_id)

    def _wake_all_cases(self) -> None:
        for case_id in list(self._loops):
            self._wake_case(case_id)

    def _wake_case(self, case_id: int | None) -> None:
        if case_id is None:
            return
        self._case_wakes.setdefault(case_id, asyncio.Event()).set()
        if case_id not in self._loops or self._loops[case_id].done():
            self._loops[case_id] = asyncio.create_task(self._case_loop(case_id))

    async def _case_loop(self, case_id: int) -> None:
        """Repeat: take in new results, make one pass, wait for news or for the next look.

        A case that keeps failing is tried until closing time, because a later answer can still get it going.
        """
        wake = self._case_wakes[case_id]
        failures = 0
        while True:
            wake.clear()
            try:
                if failures >= _TRIES and self._run.now >= self._run.closing_time:
                    await close_unfinished(await CaseFile.load(self._run, case_id))
                    return
                if failures == _TRIES:
                    await self._call_an_officer(case_id)
                look_again = await self._one_pass(case_id)
                if look_again is None:
                    return
                seconds, failures = max(0.5, self._run.clock.seconds_until(look_again)), 0
            except Exception as error:
                _log_problem(f"case {case_id}", error)
                if self._run.now >= self._run.ends_at:
                    return
                seconds = _RETRY_SECONDS
                failures += not _is_out_of_reach(error)
            try:
                await asyncio.wait_for(wake.wait(), timeout=seconds)
            except TimeoutError:
                continue

    async def _call_an_officer(self, case_id: int) -> None:
        """We keep trying, but money may be moving, so somebody should know now and not at closing time."""
        why = "Our system failed on this case several times in a row. It keeps trying, but an officer should look now."
        async with self._db.transaction() as session:
            await session.execute(update(Case).where(Case.id == case_id).values(urgent=why))
            add_step(session, self._run, StepKind.PROBLEM, "We have trouble with this case", why, case_id=case_id)

    async def _one_pass(self, case_id: int) -> datetime | None:
        file = await self._up_to_date(case_id)
        if file.case.closed_at is not None:
            return None
        return await _LOOPS[CaseKind(file.case.kind)](file, self._sender).advance()

    async def _up_to_date(self, case_id: int) -> CaseFile:
        """An answer can arrive just after we took answers in. Such a request would look finished but without any
        freeze, and we would ask for the same money twice. So we read again until nothing is new."""
        while True:
            await self._apply_results(case_id)
            file = await CaseFile.load(self._run, case_id)
            if all(action.applied or action.result is None for action in file.actions):
                return file

    async def _apply_results(self, case_id: int) -> None:
        """Turn finished actions into statements and freezes, each exactly once."""
        async with self._db.transaction() as session:
            done = await session.scalars(
                select(Action)
                .where(Action.case_id == case_id, Action.result.is_not(None), Action.applied.is_(False))
                .order_by(Action.id)
                .with_for_update()
            )
            for action in done:
                await apply_result(session, self._run, action)
                action.applied = True
                if account_id := action.request.get("account_id"):
                    self._run.records.forget(account_id)

    async def _finish(self) -> None:
        """The run is over. Nothing can be sent any more, so note what was left open."""
        if self._run is None:
            return
        for task in [*self._loops.values(), *self._messages.values()]:
            task.cancel()
        await asyncio.gather(*self._loops.values(), *self._messages.values(), return_exceptions=True)
        await self._sender.stop()
        async with self._db.transaction() as session:
            left = await session.scalars(
                select(Case).where(Case.session_id == self._session_id, Case.closed_at.is_(None))
            )
            for case in left:
                case.unsure = "The run ended before this case could be closed."
                add_step(
                    session, self._run, StepKind.PROBLEM, "The run ended with this case still open", case_id=case.id
                )
        log.info("run session %d ended", self._session_id)


def _is_out_of_reach(error: Exception) -> bool:
    """The database or the whole city is away. Nothing else would work either, so we wait."""
    if isinstance(error, CityError):
        return error.code in ("CITY_UNREACHABLE", "CITY_SILENT")
    return isinstance(error, (OSError, InterfaceError, OperationalError))


def _log_problem(what: str, error: Exception) -> None:
    """A city refusal is expected during outages. Anything else is our bug and needs its traceback."""
    if isinstance(error, CityError):
        log.warning("%s: the city answered %s, trying again", what, error.code)
    else:
        log.error("%s failed, trying again", what, exc_info=error)
