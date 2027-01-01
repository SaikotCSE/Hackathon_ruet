"""Typed access to the Byte City API. Knows its limits and what each failure means."""

import asyncio
import time
from collections import defaultdict
from datetime import datetime
from typing import Any

import httpx

# The city allows 10 requests a second for each run.
_REQUESTS_PER_SECOND = 9
_READ_ATTEMPTS = 4
# The most transfers that the city returns at once.
TRANSFERS_PER_PAGE = 200


class CityError(Exception):
    """The city refused a request. `code` is its fixed error code."""

    def __init__(self, code: str, message: str = "", body: dict | None = None) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.body = body or {}


class DidNotHappen(CityError):
    """The bank is down and the request had no effect, so sending it again is safe."""


class OutcomeUnknown(CityError):
    """No answer came. The request may or may not have worked: check before repeating it."""


class RequestPacer:
    """Spreads requests out evenly, so a burst of lookups never hits the city's limit."""

    def __init__(self, per_second: float) -> None:
        self._gap = 1 / per_second
        self._next_slot = 0.0

    async def wait(self) -> None:
        now = time.monotonic()
        slot = max(self._next_slot, now)
        self._next_slot = slot + self._gap
        if slot > now:
            await asyncio.sleep(slot - now)


class CityClient:
    def __init__(self, url: str, key: str) -> None:
        self.url = url.rstrip("/")
        self._http = httpx.AsyncClient(
            base_url=self.url,
            headers={"Authorization": f"Bearer {key}"},
            timeout=httpx.Timeout(15, connect=5),
        )
        self._pacers: dict[str, RequestPacer] = defaultdict(lambda: RequestPacer(_REQUESTS_PER_SECOND))

    async def close(self) -> None:
        await self._http.aclose()

    async def count_documents(self) -> int:
        """Needs no run, so it shows whether the address and the key are right. Tried only once."""
        return (await self._send("no run", "GET", "/v1/documents", params={"limit": 1})).json()["total"]

    # Runs

    async def connect_bank(self, run: str, bank: str, token: str) -> None:
        await self._act(run, f"/banks/{bank}/connect", {"token": token})

    async def run(self, run: str) -> dict:
        return await self._read(run, "")

    async def events_after(self, run: str, n: int) -> list[dict]:
        return (await self._read(run, "/inbox", after=n))["events"]

    # Lookups

    async def transfer(self, run: str, ref: str) -> dict:
        return await self._read(run, f"/transfers/{ref}")

    async def account(self, run: str, account_id: str) -> dict:
        return await self._read(run, f"/accounts/{account_id}")

    async def account_transfers(self, run: str, account_id: str, until: datetime | None = None) -> list[dict]:
        """One page, newest first. `until` asks for the page that ends at this time."""
        params = {"to": until.isoformat()} if until else {}
        return (await self._read(run, f"/accounts/{account_id}/transfers", **params))["transfers"]

    async def action(self, run: str, action_id: str) -> dict:
        return await self._read(run, f"/actions/{action_id}")

    async def freeze(self, run: str, freeze_id: str) -> dict:
        return await self._read(run, f"/freezes/{freeze_id}")

    async def file(self, url: str, run: str) -> bytes:
        return (await self._get(run, url)).content

    # Cases

    async def reply(self, run: str, message_id: str, text: str) -> None:
        await self._act(run, f"/messages/{message_id}/reply", {"message": text})

    async def open_case(self, run: str, message_id: str) -> str:
        """Opening twice is harmless: the city names the case that already has the message."""
        try:
            return (await self._act(run, "/cases", {"message_ids": [message_id]}))["case_id"]
        except CityError as error:
            if error.code == "MESSAGE_IN_CASE":
                return error.body["case_id"]
            raise

    async def add_message(self, run: str, case_id: str, message_id: str) -> None:
        try:
            await self._act(run, f"/cases/{case_id}/messages", {"message_id": message_id})
        except CityError as error:
            if error.code != "MESSAGE_IN_CASE":
                raise

    async def start_action(self, run: str, case_id: str, request: dict, idempotency_key: str) -> dict:
        return await self._act(run, f"/cases/{case_id}/actions", request, idempotency_key)

    async def close_case(self, run: str, case_id: str, closing: dict) -> None:
        await self._act(run, f"/cases/{case_id}/close", closing)

    # Transport

    async def _read(self, run: str, path: str, **params: Any) -> dict:
        return (await self._get(run, f"/v1/runs/{run}{path}", params)).json()

    async def _get(self, run: str, path: str, params: dict | None = None) -> httpx.Response:
        """Reading has no side effects, so any temporary failure is simply tried again."""
        for attempt in range(1, _READ_ATTEMPTS + 1):
            try:
                return await self._send(run, "GET", path, params=params)
            except (OutcomeUnknown, DidNotHappen):
                if attempt == _READ_ATTEMPTS:
                    raise
                await asyncio.sleep(0.3 * 2**attempt)
        raise AssertionError("unreachable")

    async def _act(self, run: str, path: str, body: dict, idempotency_key: str | None = None) -> dict:
        headers = {"Idempotency-Key": idempotency_key} if idempotency_key else None
        return (await self._send(run, "POST", f"/v1/runs/{run}{path}", json=body, headers=headers)).json()

    async def _send(self, run: str, method: str, path: str, **options: Any) -> httpx.Response:
        while True:
            await self._pacers[run].wait()
            try:
                response = await self._http.request(method, path, **options)
            except (httpx.ConnectError, httpx.ConnectTimeout) as error:
                raise DidNotHappen("CITY_UNREACHABLE", type(error).__name__) from error
            except httpx.HTTPError as error:
                raise OutcomeUnknown("CITY_SILENT", type(error).__name__) from error
            if response.is_success:
                return response
            error = _error_from(response)
            if error.code != "SLOW_DOWN":
                raise error
            await asyncio.sleep(0.3)


def _error_from(response: httpx.Response) -> CityError:
    try:
        body = response.json()
    except ValueError:
        body = {}
    code, message = body.get("error", f"HTTP_{response.status_code}"), body.get("message", "")
    if code == "BANK_UNAVAILABLE":
        return DidNotHappen(code, message, body)
    if code == "BANK_TIMEOUT" or response.status_code >= 500:
        return OutcomeUnknown(code, message, body)
    return CityError(code, message, body)
