"""The administrator's check of the city's address and key, and of the Gemini keys."""

from types import SimpleNamespace

import httpx
from fastapi import FastAPI

from app.city.client import CityClient
from app.llm.gemini import KeyRejected
from app.portal.access import admin_only
from app.portal.admin_routes import router


async def check(city_answers) -> list[dict]:
    """Presses the button while the city answers as given, and one of two Gemini keys is refused."""

    async def check_keys():
        return [None, KeyRejected("PERMISSION_DENIED")]

    city = CityClient("https://city.example.test", "right-key")
    city._http = httpx.AsyncClient(base_url=city.url, transport=httpx.MockTransport(city_answers))
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[admin_only] = lambda: None
    app.state.services = SimpleNamespace(city=city, llm=SimpleNamespace(check_keys=check_keys))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://us") as browser:
        answer = await browser.post("/api/admin/connection-check")
    assert answer.status_code == 200
    return answer.json()


async def test_says_what_works_and_what_does_not():
    city, first_key, second_key = await check(lambda request: httpx.Response(200, json={"total": 12}))
    assert (city["works"], city["detail"]) == (True, "12 bank documents")
    assert (first_key["works"], first_key["detail"]) == (True, "answers")
    assert (second_key["works"], second_key["detail"]) == (False, "PERMISSION_DENIED")


async def test_a_wrong_key_or_address_of_the_city_is_an_answer_too():
    refused = await check(lambda request: httpx.Response(401, json={"error": "WRONG_KEY", "message": "No."}))
    assert (refused[0]["works"], refused[0]["detail"]) == (False, "WRONG_KEY")

    def nobody_there(request):
        raise httpx.ConnectError("nobody there")

    assert (await check(nobody_there))[0]["detail"] == "CITY_UNREACHABLE"
    web_page = await check(lambda request: httpx.Response(200, text="<html>Dashboard</html>"))
    assert (web_page[0]["works"], web_page[0]["detail"]) == (False, "not the city's API")
