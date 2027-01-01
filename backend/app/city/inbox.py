"""Stores every event exactly once, in the run it belongs to."""

import asyncio
from collections import defaultdict
from collections.abc import Callable
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.city.tables import Event, RunSession, RunStatus
from app.db import Database, utc_now


class Inbox:
    def __init__(self, db: Database, server: str, on_new_event: Callable[[int], None]) -> None:
        self._db = db
        self._server = server
        self._on_new_event = on_new_event
        # Several banks join at the same moment; one lock per run id keeps them in one session.
        self._locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)

    async def store(self, event: dict) -> bool:
        """Returns False for an event we already have. Waking the worker twice is harmless."""
        event = _storable(event)
        async with self._locks[event["run_id"]], self._db.transaction() as session:
            run, replaced = await self._run_of(session, event)
            row = insert(Event).values(
                session_id=run.id,
                n=event["n"],
                kind=event["kind"],
                at=datetime.fromisoformat(event["at"]),
                payload=event,
                received_at=utc_now(),
            )
            count = await session.scalar(
                row.on_conflict_do_update(
                    index_elements=["session_id", "n"], set_={"times_received": Event.times_received + 1}
                ).returning(Event.times_received)
            )
        self._on_new_event(run.id)
        if replaced is not None:
            self._on_new_event(replaced.id)
        return count == 1

    async def _run_of(self, session: AsyncSession, event: dict) -> tuple[RunSession, RunSession | None]:
        """The run this event belongs to and, if it takes over a used name, the unfinished run that it replaces."""
        run = await session.scalar(
            select(RunSession)
            .where(RunSession.server == self._server, RunSession.run_id == event["run_id"])
            .order_by(RunSession.id.desc())
            .limit(1)
        )
        replaced = None
        joining = event["kind"] == "BANK_JOINED"
        if run is not None and joining and await self._opens_another_run(session, run, event):
            if run.status != RunStatus.ENDED:
                # The city knows only the new run now, so the old one must not act any more.
                run.status, replaced = RunStatus.ENDED, run
            run = None
        if run is None:
            run = RunSession(server=self._server, run_id=event["run_id"], bank_tokens={})
            session.add(run)
        if joining:
            run.bank_tokens = {**run.bank_tokens, event["bank"]: event["token"]}
        await session.flush()
        return run, replaced

    async def _opens_another_run(self, session: AsyncSession, run: RunSession, event: dict) -> bool:
        """Each run gives a bank a new token and uses each event number once."""
        token = run.bank_tokens.get(event["bank"])
        if token is not None:
            return token != event["token"]
        number_used = select(Event.id).where(Event.session_id == run.id, Event.n == event["n"])
        return run.status == RunStatus.ENDED or await session.scalar(number_used) is not None


def _storable(value: Any) -> Any:
    """Postgres refuses NUL and broken characters. One of them in a message must not keep it from being read."""
    if isinstance(value, str):
        return value.replace("\x00", "").encode("utf-8", "replace").decode("utf-8")
    if isinstance(value, list):
        return [_storable(item) for item in value]
    if isinstance(value, dict):
        return {key: _storable(item) for key, item in value.items()}
    return value
