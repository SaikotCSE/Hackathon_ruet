"""How a case ends when the money has moved on before anybody wrote. Needs the database golden_hour_test."""

import pytest

from app.engine.tables import Case, Step
from app.engine.trace import CASH
from tests.fake_city import FakeCity
from tests.live import THEFT, TRICKED, WORDS, play, rows, start
from tests.people import MULE, SECOND_MULE, SHOP, VICTIM, paid


async def report(db, city: FakeCity, ref: str) -> dict:
    """One victim writes, and nobody answers our questions."""
    engine = start(db, city, TRICKED)
    await city.begin("BCB", "DOEL", "NEON")
    await city.write("MSG-1", "BCB", VICTIM, WORDS, ref)
    await city.until_the_end()
    await engine.stop()
    return city.closings["K-MSG-1"]


@pytest.mark.parametrize(
    "onward, frozen, outcome",
    [
        ([(CASH, 40_000)], [], "LOST"),
        ([(CASH, 25_000)], [(MULE, 15_000)], "PARTIAL"),
        ([(SHOP, 40_000)], [], "LOST"),
        ([(SECOND_MULE, 24_000), (CASH, 16_000)], [(SECOND_MULE, 24_000)], "PARTIAL"),
    ],
)
def test_only_what_is_left_is_frozen_and_the_outcome_says_so(quick, onward, frozen, outcome):
    payments = [THEFT, *(paid(f"TX-71000{n}", MULE, to, amount, -3 + n) for n, (to, amount) in enumerate(onward))]

    async def scenario(db, city):
        closing = await report(db, city, THEFT.ref)
        assert [(request["account_id"], request["amount"]) for request in city.sent("REQUEST_FREEZE")] == frozen
        assert closing["outcome"] == outcome
        assert "40,000" in closing["message_to_caller"]
        assert not [step for step in await rows(db, city, Step) if step.kind == "problem"]

    play(scenario, payments=payments)


def test_a_shop_keeps_its_income_and_the_victim_hears_why(quick):
    bought = paid("TX-720001", VICTIM, SHOP, 9_000, -4)

    async def scenario(db, city):
        closing = await report(db, city, bought.ref)
        assert city.sent("REQUEST_FREEZE") == []
        assert closing["outcome"] == "LOST"
        assert "a working business" in closing["message_to_caller"]
        [case] = await rows(db, city, Case)
        assert case.outcome == "spent"

    play(scenario, payments=[bought])
