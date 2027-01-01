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
            run = await self._run_of(session, event)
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
        return count == 1

    async def _run_of(self, session: AsyncSession, event: dict) -> RunSession:
        """The latest session with this run id, or a new one when the event opens another run."""
        run = await session.scalar(
            select(RunSession)
            .where(RunSession.server == self._server, RunSession.run_id == event["run_id"])
            .order_by(RunSession.id.desc())
            .limit(1)
        )
        joining = event["kind"] == "BANK_JOINED"
        if run is not None and joining:
            known_token = run.bank_tokens.get(event["bank"])
            another_run = known_token not in (None, event["token"]) or (
                known_token is None and run.status != RunStatus.JOINING
            )
            if another_run:
                run = None
        if run is None:
            run = RunSession(server=self._server, run_id=event["run_id"], bank_tokens={})
            session.add(run)
        if joining:
            run.bank_tokens = {**run.bank_tokens, event["bank"]: event["token"]}
        await session.flush()
        return run


def _storable(value: Any) -> Any:
    """Postgres refuses NUL and broken characters. One of them in a message must not keep it from being read."""
    if isinstance(value, str):
        return value.replace("\x00", "").encode("utf-8", "replace").decode("utf-8")
    if isinstance(value, list):
        return [_storable(item) for item in value]
    if isinstance(value, dict):
        return {key: _storable(item) for key, item in value.items()}
    return value
