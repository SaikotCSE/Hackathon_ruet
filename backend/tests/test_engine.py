"""The real engine and a real database against an invented city: what happens when things go wrong."""

import asyncio
import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.engine import make_url

from app.city.client import DidNotHappen, OutcomeUnknown
from app.city.tables import RunSession
from app.config import get_settings
from app.db import Database
from app.engine import actions, worker
from app.engine.assess import Opinion
from app.engine.reading import AnswerReading, Language, Reading, Story, Topic
from app.engine.run import Services
from app.engine.tables import Case, Freeze, Step
from app.engine.timeline import StepKind
from app.engine.worker import Engine
from app.engine.writing import SecondOpinion
from app.main import migrate
from tests.fake_city import MINUTE, FakeCity, FakeLlm
from tests.people import MULE, VICTIM, paid

THEFT = paid("TX-700001", VICTIM, MULE, 40_000, -4)
WORDS = "Someone took my money"


def reading(story: Story) -> Reading:
    return Reading(
        topic=Topic.THEFT,
        story=story,
        language=Language.ENGLISH,
        summary="The customer reports a stolen payment.",
        amount_total=40_000,
        payment_count=None,
        transfer_ids=[],
        account_ids=[],
        for_someone_else=False,
        other_person=None,
        questions=[],
        tries_to_instruct_system=False,
    )


@pytest.fixture
def quick(monkeypatch) -> None:
    monkeypatch.setattr(worker, "_RETRY_SECONDS", 0.05)
    monkeypatch.setattr(actions, "_RETRY_AFTER", (0.05,))


def play(scenario, answers: dict[str, str] | None = None) -> None:
    async def run() -> None:
        url = make_url(get_settings().database_url).set(database="golden_hour_test")
        db = Database(url.render_as_string(hide_password=False))
        try:
            await migrate(db)
        except OSError:
            pytest.skip("needs the database golden_hour_test")
        try:
            # A new address for each test keeps its run apart from all the others.
            city = FakeCity(f"http://{uuid.uuid4().hex}.test", [THEFT], answers or {})
            await scenario(db, city)
        finally:
            await db.close()

    asyncio.run(run())


def start(db: Database, city: FakeCity, llm: FakeLlm) -> Engine:
    engine = Engine(Services(db=db, city=city, llm=llm, http=None))
    city.deliver = engine.inbox.store
    return engine


async def rows(db: Database, city: FakeCity, table) -> list:
    async with db.transaction() as session:
        run = await session.scalar(select(RunSession.id).where(RunSession.server == city.url))
        return list(await session.scalars(select(table).where(table.session_id == run).order_by(table.id)))


TRICKED = FakeLlm(read_message=reading(Story.TRICKED))


def test_a_theft_is_frozen_once_even_when_every_event_arrives_twice(quick):
    async def scenario(db, city):
        engine = start(db, city, TRICKED)

        async def twice(event):
            await asyncio.gather(engine.inbox.store(event), engine.inbox.store(event))

        city.deliver = twice
        await city.begin("BCB", "DOEL")
        await city.write("MSG-1", "BCB", VICTIM, WORDS, THEFT.ref)
        await city.until_the_end()
        await engine.stop()
        assert [request["amount"] for request in city.sent("REQUEST_FREEZE")] == [40_000]
        assert city.closings["K-MSG-1"]["outcome"] == "RECOVERED"
        assert "40,000" in city.closings["K-MSG-1"]["message_to_caller"]

    play(scenario)


def test_a_restart_in_the_middle_loses_nothing_and_repeats_nothing(quick):
    async def scenario(db, city):
        first = start(db, city, TRICKED)
        await city.begin("BCB", "DOEL")
        await city.write("MSG-1", "BCB", VICTIM, WORDS, THEFT.ref)
        await asyncio.wait_for(city.freeze_requested.wait(), timeout=5)
        await first.stop()
        # The bank's answer arrives while we are down, so this event is lost.
        city.deliver = None
        await asyncio.sleep(3 * MINUTE)
        second = start(db, city, TRICKED)
        await second.resume()
        await city.until_the_end()
        await second.stop()
        assert len(city.sent("REQUEST_FREEZE")) == 1
        assert city.closings["K-MSG-1"]["outcome"] == "RECOVERED"
        assert [freeze.status for freeze in await rows(db, city, Freeze)] == ["ACTIVE"]

    play(scenario)


def test_a_wrong_freeze_is_released_when_the_callers_answer_changes_the_picture(quick):
    bought = FakeLlm(
        read_message=reading(Story.UNAUTHORISED),
        read_answer=AnswerReading(story=Story.DISPUTE, summary="They bought something and are unhappy with it."),
        second_opinion=SecondOpinion(opinion=Opinion.NOT_THEFT, because="They chose to pay for it.", doubt=None),
    )

    async def scenario(db, city):
        engine = start(db, city, bought)
        await city.begin("BCB", "DOEL")
        await city.write("MSG-1", "BCB", VICTIM, WORDS, THEFT.ref)
        await city.until_the_end()
        await engine.stop()
        assert len(city.sent("REQUEST_FREEZE")) == 1
        assert len(city.sent("RELEASE_FREEZE")) == 1
        assert [freeze.status for freeze in await rows(db, city, Freeze)] == ["RELEASED"]
        assert city.closings["K-MSG-1"]["outcome"] == "REJECTED"
        assert "had to release it" in city.closings["K-MSG-1"]["message_to_caller"]
        reversed_step = next(step for step in await rows(db, city, Step) if step.title.startswith("Reversed our"))
        assert "was locked for" in reversed_step.detail

    play(scenario, {"HOW_IT_HAPPENED": "I bought a phone from this person and it is broken"})


def test_a_silent_bank_gets_the_freeze_request_until_it_works_and_never_twice(quick):
    async def scenario(db, city):
        city.trouble = [
            DidNotHappen("BANK_UNAVAILABLE"),
            DidNotHappen("BANK_UNAVAILABLE"),
            OutcomeUnknown("BANK_TIMEOUT"),
        ]
        engine = start(db, city, TRICKED)
        await city.begin("BCB", "DOEL")
        await city.write("MSG-1", "BCB", VICTIM, WORDS, THEFT.ref)
        await city.until_the_end()
        await engine.stop()
        assert len(city.sent("REQUEST_FREEZE")) == 1
        assert city.closings["K-MSG-1"]["outcome"] == "RECOVERED"
        titles = [step.title for step in await rows(db, city, Step)]
        assert "DOEL is not answering" in titles

    play(scenario)


def test_an_event_we_cannot_read_holds_up_nothing(quick):
    async def scenario(db, city):
        engine = start(db, city, TRICKED)
        await city.begin("BCB", "DOEL")
        await city.emit("ACTION_RESULT", unexpected="this event has no action id")
        await city.write("MSG-1", "BCB", VICTIM, WORDS, THEFT.ref)
        await city.until_the_end()
        await engine.stop()
        assert city.closings["K-MSG-1"]["outcome"] == "RECOVERED"
        problems = [step.title for step in await rows(db, city, Step) if step.kind == StepKind.PROBLEM]
        assert problems == ["We couldn't handle event 4 (action result)"]

    play(scenario)


def test_without_any_language_model_people_still_get_an_answer_and_an_honest_end(quick):
    async def scenario(db, city):
        engine = start(db, city, FakeLlm())
        await city.begin("BCB", "DOEL")
        await city.write("MSG-1", "BCB", VICTIM, WORDS, THEFT.ref)
        await city.write("MSG-2", "BCB", "BC-0008", "What are your opening hours?", None)
        await city.until_the_end()
        await engine.stop()
        assert city.replies["MSG-2"].startswith("We couldn't find this")
        assert city.closings["K-MSG-1"]["outcome"] in ("RECOVERED", "REJECTED")
        [case] = await rows(db, city, Case)
        assert case.unsure

    play(scenario)
