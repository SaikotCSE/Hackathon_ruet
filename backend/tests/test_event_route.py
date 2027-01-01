import asyncio
from types import SimpleNamespace

import httpx
from sqlalchemy.exc import OperationalError

from app.main import create_app

KEY = {"Authorization": "Bearer right-key"}
EVENT = {"run_id": "R-1", "n": 1, "kind": "MESSAGE", "at": "2027-03-10T22:00:00+06:00"}


class Inbox:
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error

    async def store(self, event: dict) -> bool:
        if self.error:
            raise self.error
        return True


def send(path: str = "/events", inbox: Inbox | None = None, **request) -> httpx.Response:
    app = create_app()
    app.state.settings = SimpleNamespace(city_key="right-key")
    app.state.inbox = inbox or Inbox()

    async def post() -> httpx.Response:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            return await client.post(path, **request)

    return asyncio.run(post())


def test_an_event_is_taken_only_with_the_right_key():
    assert send(json=EVENT, headers=KEY).status_code == 200
    assert send(json=EVENT, headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert send(json=EVENT).status_code == 401


def test_the_connection_check_works_while_the_database_is_away():
    broken = Inbox(OperationalError("select 1", {}, Exception("gone")))
    assert send(json=EVENT | {"kind": "CONNECTION_CHECK"}, headers=KEY, inbox=broken).status_code == 200


def test_without_a_database_the_city_is_asked_to_send_the_event_again():
    for error in (OperationalError("insert", {}, Exception("gone")), ConnectionRefusedError()):
        assert send(json=EVENT, headers=KEY, inbox=Inbox(error)).status_code == 503


def test_something_that_is_not_an_event_is_refused_and_breaks_nothing():
    assert send(content=b"not json", headers=KEY).status_code == 422
    assert send(json=["a", "list"], headers=KEY).status_code == 422
    assert send(json={"kind": "MESSAGE"}, headers=KEY).status_code == 422


def test_a_trailing_slash_is_an_honest_404_and_not_a_redirect():
    assert send("/events/", json=EVENT, headers=KEY).status_code == 404
