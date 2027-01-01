"""A tiny Byte City with invented people, and a language model with fixed answers.

`FakeCity` has the same methods as `CityClient`, so the real engine and a real database run against it.
"""

import asyncio
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta

from pydantic import BaseModel

from app.city.client import TRANSFERS_PER_PAGE, CityError
from app.city.records import bank_of
from app.db import utc_now
from app.engine.trace import CASH, Payment
from tests.people import SHOP, START, account

MINUTE = 0.2  # real seconds for one city minute
LENGTH = 16  # city minutes in one run
ANSWER_TAKES = 2  # city minutes until a caller or a bank answers
BALANCE = 900_000  # of every account
CODE = "482913"  # what every phone receives


def pdf(file_id: str) -> dict:
    """A file as the city announces it."""
    return {"id": file_id, "url": f"/files/{file_id}", "name": "scan.pdf", "content_type": "application/pdf"}


class FakeCity:
    def __init__(self, url: str, payments: list[Payment], answers: dict) -> None:
        """`answers` has what callers say, by what they are asked, or by message and what they are asked."""
        self.url = url
        self.payments = {payment.ref: payment for payment in payments}
        self.answers = answers
        self.events: list[dict] = []
        self.requests: list[dict] = []
        self.replies: dict[str, str] = {}
        self.closings: dict[str, dict] = {}
        # Set by a test: where events go, and what goes wrong with the next freeze requests.
        self.deliver: Callable[[dict], Awaitable] | None = None
        self.trouble: list[CityError] = []
        # Why a bank refuses the next freeze requests.
        self.refusals: list[str] = []
        self.new_sims: dict[str, datetime] = {}
        # Files that come with an answer, by what was asked.
        self.attached: dict[str, list[dict]] = {}
        self._actions: dict[str, dict] = {}
        self._by_key: dict[str, str] = {}
        self._cases: dict[str, list[str]] = {}
        self._freezes: dict[str, dict] = {}
        self._background: set[asyncio.Task] = set()
        self._over = asyncio.Event()
        self.freeze_requested = asyncio.Event()
        self._began = utc_now()
        self._starts = 1

    def restart(self) -> None:
        """A city that starts again forgets its runs, and counts them from R-1 again."""
        for task in self._background:
            task.cancel()
        deliver, starts = self.deliver, self._starts + 1
        self.__init__(self.url, list(self.payments.values()), self.answers)
        self.deliver, self._starts = deliver, starts

    # The story

    def now(self) -> datetime:
        return START + timedelta(minutes=(utc_now() - self._began).total_seconds() / MINUTE)

    async def begin(self, *banks: str) -> None:
        self._began = utc_now()
        for bank in banks:
            await self.emit("BANK_JOINED", bank=bank, token=f"{self._starts}-{bank}")
        ends_at = START + timedelta(minutes=LENGTH)
        await self.emit(
            "RUN_STARTED", starts_at=START.isoformat(), ends_at=ends_at.isoformat(), seconds_per_minute=MINUTE
        )
        self._later(LENGTH, self.emit("RUN_ENDED"))

    async def write(
        self, message_id: str, bank: str, account_id: str, text: str, ref: str | None, files: tuple[dict, ...] = ()
    ) -> None:
        customer = {"id": f"C-{account_id}", "name": "Invented Person", "accounts": [account_id]}
        facts = {"bank": bank, "customer": customer, "text": text, "transfer_ref": ref, "attachments": list(files)}
        await self.emit("MESSAGE", id=message_id, **facts)

    def freeze_earlier(self, account_id: str, amount: int) -> None:
        """A freeze from before the run."""
        facts = {"account_id": account_id, "amount": amount, "basis": None, "kind": "PERMANENT", "status": "ACTIVE"}
        self._freezes["FZ-OLD"] = {"freeze_id": "FZ-OLD", **facts}

    async def emit(self, kind: str, **payload) -> None:
        event = {"run_id": "R-1", "n": len(self.events) + 1, "kind": kind, "at": self.now().isoformat(), **payload}
        self.events.append(event)
        if self.deliver is not None:
            await self.deliver(event)
        if kind == "RUN_ENDED":
            self._over.set()

    async def until_the_end(self) -> None:
        await asyncio.wait_for(self._over.wait(), timeout=3 * LENGTH * MINUTE)
        await asyncio.sleep(0.3)

    def sent(self, kind: str) -> list[dict]:
        return [request for request in self.requests if request["type"] == kind]

    def _later(self, minutes: float, what: Awaitable) -> None:
        async def wait() -> None:
            await asyncio.sleep(minutes * MINUTE)
            await what

        task = asyncio.create_task(wait())
        self._background.add(task)
        task.add_done_callback(self._background.discard)

    # The same methods as CityClient

    async def connect_bank(self, run: str, bank: str, token: str) -> None: ...

    async def run(self, run: str) -> dict:
        ended = any(event["kind"] == "RUN_ENDED" for event in self.events)
        cases = [{"case_id": case_id, "action_ids": ids} for case_id, ids in self._cases.items()]
        return {"status": "ENDED" if ended else "RUNNING", "at": self.now().isoformat(), "cases": cases}

    async def events_after(self, run: str, n: int) -> list[dict]:
        return [event for event in self.events if event["n"] > n]

    async def transfer(self, run: str, ref: str) -> dict:
        if ref not in self.payments:
            raise CityError("NOT_FOUND")
        payment = self.payments[ref]
        sides = {"from_account": payment.source, "from_bank": payment.source_bank}
        sides |= {"to_account": payment.target, "to_bank": payment.target_bank}
        return {"ref": ref, "at": payment.at.isoformat(), "amount": payment.amount, "memo": payment.memo, **sides}

    async def account(self, run: str, account_id: str) -> dict:
        known = account(account_id, "BUSINESS", usual=400_000) if account_id == SHOP else account(account_id)
        months = [{"month": m.month, "in": m.received, "out": m.sent, "count": m.count} for m in known.months]
        sim = self.new_sims.get(account_id)
        facts = {"owner": known.owner, "customer_id": "C-0", "phone": None, "balance": BALANCE}
        facts["sim_changed"] = sim and sim.isoformat()
        freezes = [freeze for freeze in self._freezes.values() if freeze["account_id"] == account_id]
        return facts | {
            "account_id": account_id,
            "bank": known.bank,
            "type": known.type,
            "opened": known.opened.isoformat(),
            "monthly": months,
            "freezes": freezes,
        }

    async def account_transfers(self, run: str, account_id: str, until: datetime | None = None) -> list[dict]:
        rows, latest = [], min(until or self.now(), self.now())
        for payment in sorted(self.payments.values(), key=lambda p: p.at, reverse=True):
            if account_id not in (payment.source, payment.target) or payment.at > latest:
                continue
            out = payment.source == account_id
            other = payment.target if out else payment.source
            rows.append(
                {
                    "ref": payment.ref,
                    "at": payment.at.isoformat(),
                    "amount": payment.amount,
                    "dir": "OUT" if out else "IN",
                    "other": None if other == CASH else other,
                    "other_bank": CASH if other == CASH else bank_of(other),
                    "memo": payment.memo,
                }
            )
        return rows[:TRANSFERS_PER_PAGE]

    async def open_case(self, run: str, message_id: str) -> str:
        self._cases.setdefault(f"K-{message_id}", [])
        return f"K-{message_id}"

    async def add_message(self, run: str, case_id: str, message_id: str) -> None: ...

    async def file(self, url: str, run: str) -> bytes:
        return url.encode()

    async def reply(self, run: str, message_id: str, text: str) -> None:
        self.replies[message_id] = text

    async def close_case(self, run: str, case_id: str, closing: dict) -> None:
        self.closings[case_id] = closing

    async def action(self, run: str, action_id: str) -> dict:
        return self._actions[action_id]

    async def start_action(self, run: str, case_id: str, request: dict, idempotency_key: str) -> dict:
        if idempotency_key in self._by_key:
            return self._actions[self._by_key[idempotency_key]]
        problem = self.trouble.pop(0) if self.trouble and request["type"] == "REQUEST_FREEZE" else None
        if problem is not None and problem.code == "BANK_UNAVAILABLE":
            raise problem
        action_id = f"A-{len(self._actions) + 1}"
        started_at, ready_at = self.now().isoformat(), (self.now() + timedelta(minutes=ANSWER_TAKES)).isoformat()
        facts = {"action_id": action_id, "type": request["type"], "started_at": started_at, "ready_at": ready_at}
        self._actions[action_id] = facts | {"result": None, "request": request}
        self._by_key[idempotency_key] = action_id
        self._cases[case_id].append(action_id)
        self.requests.append(request)
        if request["type"] == "REQUEST_FREEZE":
            self.freeze_requested.set()
        self._later(ANSWER_TAKES, self._finish(action_id))
        if problem is not None:
            raise problem
        return self._actions[action_id]

    async def _finish(self, action_id: str) -> None:
        action = self._actions[action_id]
        action["result"] = self._result_of(action["request"])
        await self.emit("ACTION_RESULT", action_id=action_id, result=action["result"])

    def _answer(self, request: dict) -> str | None:
        return self.answers.get((request.get("message_id"), request["info"])) or self.answers.get(request["info"])

    def _result_of(self, request: dict) -> dict:
        match request["type"]:
            case "ASK_CALLER" if text := self._answer(request):
                files = self.attached.get(request["info"], [])
                return {
                    "status": "AVAILABLE",
                    "evidence_id": f"ST-{request['info']}",
                    "text": text,
                    "attachments": files,
                }
            case "ASK_CALLER":
                return {"status": "NONE"}
            case "REQUEST_FREEZE" if self.refusals:
                return {"status": "REJECTED", "reason": self.refusals.pop(0)}
            case "REQUEST_FREEZE":
                freeze_id = f"FZ-{len(self._freezes) + 1}"
                kept = {key: request[key] for key in ("account_id", "amount", "basis")}
                self._freezes[freeze_id] = {"freeze_id": freeze_id, "kind": "PERMANENT", "status": "ACTIVE", **kept}
                return {"status": "ACCEPTED", "freeze_id": freeze_id, "kind": "PERMANENT"}
            case "RELEASE_FREEZE":
                self._freezes[request["freeze_id"]]["status"] = "RELEASED"
                return {"status": "ACCEPTED"}
            case "SEND_CODE":
                return {"phone": "01XXX-000000", "code": CODE}
            case "LIST_REQUESTS":
                done = [a for a in self._actions.values() if a["type"] == "REQUEST_FREEZE"]
                # The bank writes down the time by its own clock, so the minute can differ.
                later = timedelta(seconds=50)
                sent = [(datetime.fromisoformat(a["started_at"]) + later).isoformat() for a in done]
                return {"requests": [{"sent_at": at, **a["request"]} for at, a in zip(sent, done, strict=True)]}
            case _:
                return {"ends_at": (self.now() + timedelta(minutes=30)).isoformat()}


class FakeLlm:
    """Gives a fixed answer for each purpose, and None for the others, as when no model is available.

    A function instead of an answer gets the text that the model would read.
    """

    def __init__(self, **answers: BaseModel | Callable[[str], BaseModel]) -> None:
        self.answers = answers
        self.prompts: dict[str, list] = {}

    async def ask(self, purpose: str, prompt, schema, pace, subject, *, is_decision: bool = False):
        self.prompts.setdefault(purpose, []).append(prompt)
        answer = self.answers.get(purpose.replace(" ", "_"))
        return answer(prompt.content) if callable(answer) else answer
