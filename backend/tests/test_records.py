"""How we read long lists of payments from the city."""

import asyncio

import httpx

from app.city.client import CityClient
from app.city.records import Records
from tests.fake_city import FakeCity
from tests.people import SHOP, VICTIM, minute, paid


class CountingCity(FakeCity):
    pages = 0

    async def account_transfers(self, *args) -> list[dict]:
        self.pages += 1
        return await super().account_transfers(*args)


def test_a_busy_account_is_read_back_to_its_first_payment_and_only_once():
    # Three payments share each minute, so a page can end between two of the same moment.
    city = CountingCity("", [paid(f"TX-{10_000 + n}", VICTIM, SHOP, 1_000, -(n // 3)) for n in range(450)], {})

    async def read() -> None:
        records = Records(city, "R-1", max_age=60)
        assert len(await records.payments(SHOP)) == 450
        assert city.pages == 3
        new = paid("TX-20000", VICTIM, SHOP, 1_000, -0.5)
        city.payments[new.ref] = new
        records.forget(SHOP)
        payments = await records.payments(SHOP)
        assert (len(payments), new.ref in {p.ref for p in payments}) == (451, True)
        assert city.pages == 4, "older pages never change, so they are not read again"

    asyncio.run(read())


def test_a_list_that_brings_nothing_new_is_not_read_forever():
    city = CountingCity("", [paid(f"TX-{10_000 + n}", VICTIM, SHOP, 1_000, -1) for n in range(250)], {})
    assert len(asyncio.run(Records(city, "R-1", max_age=60).payments(SHOP))) == 200
    assert city.pages == 2


def test_the_city_is_asked_for_an_older_page_by_its_time():
    asked = []

    def answer(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.params.get("to"))
        return httpx.Response(200, json={"transfers": []})

    async def read() -> None:
        client = CityClient("http://city.test", "key")
        await client.close()
        client._http = httpx.AsyncClient(base_url="http://city.test", transport=httpx.MockTransport(answer))
        await client.account_transfers("R-1", SHOP)
        await client.account_transfers("R-1", SHOP, minute(0))
        await client.close()

    asyncio.run(read())
    assert asked == [None, "2027-03-10T22:00:00+06:00"]
