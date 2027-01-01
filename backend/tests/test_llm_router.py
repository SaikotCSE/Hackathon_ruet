import asyncio
import time

import httpx
import pytest
from pydantic import BaseModel

from app.llm import gemini
from app.llm.gemini import KeyRejected, Overloaded, Prompt, QuotaExceeded, Reply
from app.llm.router import GeminiRouter, NoModelAvailable, Pace

MODELS = ["strong", "middle", "light"]
PROMPT = Prompt(instructions="Classify.", content="hello")
PACE = Pace(patience=0.05, deadline=1)


class Verdict(BaseModel):
    label: str


def says(label: str) -> Reply:
    return Reply(text=f'{{"label": "{label}"}}', input_tokens=100, output_tokens=10)


@pytest.fixture
def city(monkeypatch):
    """Replaces Gemini with a script: what each (model, key) does, and a list of calls made."""

    class FakeGemini:
        def __init__(self):
            self.behaviour = {}
            self.made = []

        async def generate(self, http, key, model, prompt, timeout):
            self.made.append((model, key))
            action = self.behaviour.get((model, key), self.behaviour.get(model, says(model)))
            if isinstance(action, (int, float)):
                await asyncio.sleep(action)
                return says(model)
            if isinstance(action, Exception):
                raise action
            return action

    fake = FakeGemini()
    monkeypatch.setattr(gemini, "generate", fake.generate)
    return fake


def router(keys=("a", "b")) -> GeminiRouter:
    return GeminiRouter(httpx.AsyncClient(), list(keys), MODELS)


async def test_most_capable_model_is_asked_first(city):
    answer = await router().ask(PROMPT, Verdict, PACE)
    assert answer.model == "strong"
    assert len(city.made) == 1


async def test_overloaded_model_is_replaced_at_once(city):
    city.behaviour["strong"] = Overloaded("UNAVAILABLE")
    started = time.monotonic()
    answer = await router().ask(PROMPT, Verdict, Pace(patience=5, deadline=10))
    assert answer.model == "middle"
    assert time.monotonic() - started < 1


async def test_silent_model_does_not_hold_up_the_answer(city):
    city.behaviour["strong"] = 30
    answer = await router().ask(PROMPT, Verdict, PACE)
    assert answer.model == "middle"
    abandoned = next(call for call in answer.calls if call.model == "strong")
    assert abandoned.input_tokens == 100, "its prompt still counts towards the cost"


async def test_slow_but_first_answer_still_wins(city):
    city.behaviour |= {"strong": 0.08, "middle": 30, "light": 30}
    assert (await router().ask(PROMPT, Verdict, PACE)).model == "strong"


async def test_quota_error_tries_the_same_model_with_another_key(city):
    city.behaviour["strong", "a"] = QuotaExceeded(30, daily=False, limit=10)
    subject = router()
    assert (await subject.ask(PROMPT, Verdict, PACE)).model == "strong"
    city.made.clear()
    await subject.ask(PROMPT, Verdict, PACE)
    assert city.made == [("strong", "b")], "the limited key is resting"


async def test_rejected_key_is_never_used_again(city):
    for model in MODELS:
        city.behaviour[model, "a"] = KeyRejected("PERMISSION_DENIED")
    subject = router()
    await subject.ask(PROMPT, Verdict, PACE)
    city.made.clear()
    for _ in range(3):
        await subject.ask(PROMPT, Verdict, PACE)
    assert {key for _, key in city.made} == {"b"}


async def test_unusable_answer_moves_to_the_next_model(city):
    city.behaviour["strong"] = Reply("not json", 100, 10)
    assert (await router().ask(PROMPT, Verdict, PACE)).model == "middle"


async def test_model_that_keeps_failing_is_skipped(city):
    city.behaviour["strong"] = Overloaded("UNAVAILABLE")
    subject = router()
    for _ in range(2):
        await subject.ask(PROMPT, Verdict, PACE)
    city.made.clear()
    await subject.ask(PROMPT, Verdict, PACE)
    assert [model for model, _ in city.made] == ["middle"]


async def test_strong_model_is_reserved_for_decisions_when_quota_runs_low(city):
    subject = router(keys=["a"])
    subject.keys.record_error(0, "strong", QuotaExceeded(0, daily=True, limit=10))
    subject.keys._rest_until.clear()
    subject.keys.restore_usage(0, "strong", 9)
    assert (await subject.ask(PROMPT, Verdict, PACE)).model == "middle"
    assert (await subject.ask(PROMPT, Verdict, PACE, is_decision=True)).model == "strong"


async def test_everything_down_is_reported_with_every_attempt(city):
    for model in MODELS:
        city.behaviour[model] = Overloaded("UNAVAILABLE")
    with pytest.raises(NoModelAvailable) as failure:
        await router().ask(PROMPT, Verdict, PACE)
    assert [call.model for call in failure.value.calls] == MODELS


async def test_total_silence_ends_at_the_deadline(city):
    for model in MODELS:
        city.behaviour[model] = 30
    started = time.monotonic()
    with pytest.raises(NoModelAvailable):
        await router().ask(PROMPT, Verdict, Pace(patience=0.05, deadline=0.3))
    assert time.monotonic() - started < 1


def test_a_mistyped_key_is_retired_but_a_malformed_question_is_not():
    def error(status: int, reason: str | None = None) -> gemini.GeminiError:
        details = [{"reason": reason}] if reason else []
        body = {"error": {"status": "INVALID_ARGUMENT", "message": "no", "details": details}}
        return gemini._error_from(httpx.Response(status, json=body))

    assert isinstance(error(400, "API_KEY_INVALID"), KeyRejected)
    assert isinstance(error(403), KeyRejected)
    assert isinstance(error(400), gemini.BadAnswer)


async def test_every_key_is_checked_on_its_own(city):
    refused = KeyRejected("PERMISSION_DENIED")
    city.behaviour["light", "b"] = refused
    gemini_router = router(keys=("a", "b", "c"))
    assert await gemini_router.check_keys() == [None, refused, None]
    assert sorted(city.made) == [("light", "a"), ("light", "b"), ("light", "c")], "decisions keep their quota"
    await gemini_router.ask(PROMPT, Verdict, PACE)
    assert city.made[-1][1] != "b", "a key that was refused isn't tried again"
