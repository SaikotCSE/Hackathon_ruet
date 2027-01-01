"""Asks Gemini and keeps a record of every attempt, so each case can show what it cost."""

import logging
from dataclasses import dataclass
from datetime import timedelta

from pydantic import BaseModel
from sqlalchemy import func, select

from app.db import Database, utc_now
from app.engine.tables import LlmCall
from app.llm.capacity import seconds_until_daily_reset
from app.llm.gemini import GeminiError, Prompt
from app.llm.router import Call, GeminiRouter, NoModelAvailable, Pace

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Subject:
    """What a call was for. Its cost is charged to the case, or to the message until a case exists."""

    session_id: int | None = None
    case_id: int | None = None
    message_row_id: int | None = None


class Llm:
    def __init__(self, router: GeminiRouter, db: Database) -> None:
        self._router = router
        self._db = db

    async def ask[T: BaseModel](
        self, purpose: str, prompt: Prompt, schema: type[T], pace: Pace, subject: Subject, *, is_decision: bool = False
    ) -> T | None:
        """None means that no model answered. Every caller has a safe path for that."""
        try:
            answer = await self._router.ask(prompt, schema, pace, is_decision=is_decision)
        except NoModelAvailable as error:
            log.warning("no model answered for %r: %s", purpose, error)
            await self._record(purpose, error.calls, subject)
            return None
        await self._record(purpose, answer.calls, subject)
        return answer.value

    async def check_keys(self) -> list[GeminiError | None]:
        return await self._router.check_keys()

    async def restore_usage(self) -> None:
        """Count the calls since the last daily reset, so a restart doesn't forget them."""
        last_reset = utc_now() - timedelta(days=1) + timedelta(seconds=seconds_until_daily_reset())
        async with self._db.transaction() as session:
            rows = await session.execute(
                select(LlmCall.key_index, LlmCall.model, func.count())
                .where(LlmCall.at >= last_reset)
                .group_by(LlmCall.key_index, LlmCall.model)
            )
            for key_index, model, count in rows:
                self._router.keys.restore_usage(key_index, model, count)

    async def _record(self, purpose: str, calls: list[Call], subject: Subject) -> None:
        async with self._db.transaction() as session:
            session.add_all(
                LlmCall(
                    session_id=subject.session_id,
                    case_id=subject.case_id,
                    message_row_id=subject.message_row_id,
                    purpose=purpose,
                    model=call.model,
                    key_index=call.key_index,
                    outcome=call.outcome,
                    input_tokens=call.input_tokens,
                    output_tokens=call.output_tokens,
                    seconds=round(call.seconds, 2),
                    cost_usd=call.cost_usd,
                )
                for call in calls
            )
