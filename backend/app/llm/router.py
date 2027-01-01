"""Gets an answer from the most capable Gemini model that is answering right now.

- Models are tried in order of capability.
- A quota or key problem moves to the next key for the same model.
- An error or unusable answer moves to the next model at once.
- A silent model is not waited for: the next one starts alongside it, and the first valid
  answer wins.
"""

import asyncio
import logging
import time
from dataclasses import dataclass, replace

import httpx
from pydantic import BaseModel, ValidationError

from app.llm import gemini
from app.llm.capacity import KeyPool, ModelHealth
from app.llm.catalog import price_of
from app.llm.gemini import BadAnswer, GeminiError, KeyRejected, Prompt, QuotaExceeded

log = logging.getLogger(__name__)

_CANCELLED = "not needed"
_PING = Prompt(instructions="Reply with the single word OK.", content="Ready?", max_output_tokens=256)
_PING_TIMEOUT = 10.0


@dataclass(frozen=True)
class Pace:
    """How long one model may stay silent, and how long the whole request may take (seconds)."""

    patience: float
    deadline: float


# One city minute is 9 seconds in judging, so urgent reading must take less than one.
URGENT = Pace(patience=4, deadline=30)
CAREFUL = Pace(patience=10, deadline=50)
# For work that no decision waits for. It must not hold up the rest of a case for long.
BRIEF = Pace(patience=4, deadline=12)
OFFLINE = Pace(patience=90, deadline=300)


@dataclass(frozen=True)
class Call:
    """One attempt, kept for the cost and failure records."""

    model: str
    key_index: int
    outcome: str
    input_tokens: int
    output_tokens: int
    seconds: float

    @property
    def cost_usd(self) -> float:
        return price_of(self.model).cost(self.input_tokens, self.output_tokens)


@dataclass(frozen=True)
class Answer[T: BaseModel]:
    value: T
    model: str
    calls: list[Call]


class NoModelAvailable(Exception):
    """Every model failed. Callers must have a safe path without an LLM."""

    def __init__(self, calls: list[Call]):
        super().__init__("; ".join(f"{call.model}: {call.outcome}" for call in calls) or "no usable key")
        self.calls = calls


class GeminiRouter:
    def __init__(self, http: httpx.AsyncClient, keys: list[str], models: list[str]) -> None:
        self._http = http
        self._models = models
        self.keys = KeyPool(keys)
        self._health = {model: ModelHealth() for model in models}
        self._retests: set[asyncio.Task] = set()

    async def ask[T: BaseModel](
        self, prompt: Prompt, schema: type[T], pace: Pace, *, is_decision: bool = False
    ) -> Answer[T]:
        """Return the first valid answer, or raise `NoModelAvailable`."""
        self._retest_skipped_models()
        prompt = replace(prompt, schema=schema.model_json_schema())
        give_up_at = time.monotonic() + pace.deadline
        calls: list[Call] = []
        running: dict[asyncio.Task, tuple[str, float]] = {}
        tried: set[str] = set()
        try:
            while True:
                time_left = give_up_at - time.monotonic()
                attempt = self._next_attempt(tried, is_decision) if time_left > 0 else None
                if attempt:
                    model, key_index = attempt
                    tried.add(model)
                    task = asyncio.create_task(self._attempt(model, key_index, prompt, schema, time_left, calls))
                    running[task] = (model, time.monotonic())
                if not running:
                    raise NoModelAvailable(calls)

                wait = pace.patience if attempt else time_left
                done, _ = await asyncio.wait(running, timeout=wait, return_when=asyncio.FIRST_COMPLETED)
                if not done and time_left <= 0:
                    raise NoModelAvailable(calls)
                for task in done:
                    model, _ = running.pop(task)
                    error = task.exception()
                    if error is None:
                        self._health[model].succeeded()
                        return Answer(task.result(), model, calls)
                    if not isinstance(error, GeminiError):
                        raise error
                    if isinstance(error, QuotaExceeded | KeyRejected):
                        tried.discard(model)  # the model is fine: try it with another key
                    else:
                        self._health[model].failed()
        finally:
            await self._cancel(running, pace)
            _estimate_cancelled(calls)

    async def check_keys(self) -> list[GeminiError | None]:
        """What is wrong with each key, in order. Asks the last model, because decisions need its quota least."""
        return await asyncio.gather(*(self._ping(self._models[-1], index) for index in range(len(self.keys))))

    def _next_attempt(self, tried: set[str], is_decision: bool) -> tuple[str, int] | None:
        """The best model we haven't tried. Falls back to reserved, then to skipped models."""
        untried = [model for model in self._models if model not in tried]
        healthy = [model for model in untried if self._health[model].available]
        unreserved = [model for model in healthy if is_decision or not self.keys.running_low(model)]
        for model in [*unreserved, *healthy, *untried]:
            key_index = self.keys.choose(model)
            if key_index is not None:
                return model, key_index
        return None

    async def _attempt[T: BaseModel](
        self, model: str, key_index: int, prompt: Prompt, schema: type[T], timeout: float, calls: list[Call]
    ) -> T:
        started = time.monotonic()
        outcome, input_tokens, output_tokens = _CANCELLED, 0, 0
        self.keys.used(key_index, model)
        try:
            reply = await gemini.generate(self._http, self.keys.secret(key_index), model, prompt, timeout)
            input_tokens, output_tokens = reply.input_tokens, reply.output_tokens
            value = schema.model_validate_json(reply.text)
            outcome = "ok"
            return value
        except ValidationError as error:
            outcome = "answer did not match the schema"
            raise BadAnswer(outcome) from error
        except GeminiError as error:
            outcome = f"{type(error).__name__}: {error}"
            self.keys.record_error(key_index, model, error)
            raise
        finally:
            seconds = time.monotonic() - started
            calls.append(Call(model, key_index, outcome, input_tokens, output_tokens, seconds))
            log.info("gemini %s key %d: %s in %.1f s", model, key_index + 1, outcome, seconds)

    async def _cancel(self, running: dict[asyncio.Task, tuple[str, float]], pace: Pace) -> None:
        """Stop the attempts that lost. One that had its chance and stayed silent counts as a failure."""
        for task, (model, started) in running.items():
            if time.monotonic() - started >= pace.patience:
                self._health[model].failed()
            task.cancel()
        await asyncio.gather(*running, return_exceptions=True)

    def _retest_skipped_models(self) -> None:
        """Check on skipped models in the background, so no case waits for one."""
        for model, health in self._health.items():
            key_index = self.keys.choose(model) if health.due_for_retest else None
            if key_index is not None:
                health.postpone()
                task = asyncio.create_task(self._retest(model, key_index))
                self._retests.add(task)
                task.add_done_callback(self._retests.discard)

    async def _retest(self, model: str, key_index: int) -> None:
        if error := await self._ping(model, key_index):
            log.info("gemini %s is still unavailable: %s", model, type(error).__name__)
        else:
            self._health[model].succeeded()
            log.info("gemini %s is answering again", model)

    async def _ping(self, model: str, key_index: int) -> GeminiError | None:
        """Asks for one word. Returns what went wrong, if anything did."""
        self.keys.used(key_index, model)
        try:
            await gemini.generate(self._http, self.keys.secret(key_index), model, _PING, _PING_TIMEOUT)
        except GeminiError as error:
            self.keys.record_error(key_index, model, error)
            return error
        return None


def _estimate_cancelled(calls: list[Call]) -> None:
    """A cancelled call reports no tokens, but it did send the same prompt as the winner."""
    prompt_tokens = max((call.input_tokens for call in calls), default=0)
    for position, call in enumerate(calls):
        if call.outcome == _CANCELLED:
            calls[position] = replace(call, input_tokens=prompt_tokens)
