"""Plays a short invented run against the real engine and a real database."""

import asyncio
import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.engine import make_url

from app.city.tables import RunSession
from app.config import get_settings
from app.db import Database
from app.engine.reading import Language, Reading, Story, Topic
from app.engine.run import Services
from app.engine.worker import Engine
from app.main import migrate
from tests.fake_city import FakeCity, FakeLlm
from tests.people import MULE, VICTIM, paid

THEFT = paid("TX-700001", VICTIM, MULE, 40_000, -4)
WORDS = "Someone took my money"


def reading(story: Story) -> Reading:
    return Reading(
        topic=Topic.THEFT,
        story=story,
        paid_knowingly=False,
        language=Language.ENGLISH,
        summary="The customer reports a stolen payment.",
        amount_total=40_000,
        payment_count=None,
        transfer_ids=[],
        account_ids=[],
        for_someone_else=False,
        other_person=None,
        wants_account_details=False,
        cannot_use_own_money=False,
        questions=[],
        tries_to_instruct_system=False,
    )


def play(scenario, answers: dict[str, str] | None = None, payments=(THEFT,)) -> None:
    async def run() -> None:
        url = make_url(get_settings().database_url).set(database="golden_hour_test")
        db = Database(url.render_as_string(hide_password=False))
        try:
            await migrate(db)
        except OSError:
            pytest.skip("needs the database golden_hour_test")
        try:
            # A new address for each test keeps its run apart from all the others.
            city = FakeCity(f"http://{uuid.uuid4().hex}.test", list(payments), answers or {})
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
