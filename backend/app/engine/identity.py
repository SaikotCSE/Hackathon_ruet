"""One pass over a case where someone asks about an account that isn't theirs.

City Notice 2 asks for a full check before anything is shared: the one-time code sent to the
account's registered phone, and a correct account of its recent activity.
"""

import re
from datetime import datetime, timedelta

from app.city.records import AccountRecord
from app.engine.actions import ActionSender
from app.engine.casefile import CaseFile
from app.engine.closing import Outcome, close_case
from app.engine.reading import ACCOUNT_ID, find_ids
from app.engine.signs import earlier_dealings
from app.engine.tables import ActionStatus
from app.engine.timeline import StepKind, taka
from app.engine.trace import CASH, SMALL_PAYMENT, Payment
from app.engine.writing import Match, compare_story
from app.llm.recorder import Subject

_LOOK_AGAIN = timedelta(minutes=2)
_SIM_TOO_NEW = timedelta(hours=72)


class AccessCase:
    def __init__(self, file: CaseFile, sender: ActionSender) -> None:
        self.file = file
        self.run = file.run
        self.case = file.case
        self.sender = sender
        self.message = file.main_message

    async def advance(self) -> datetime | None:
        account = await self._account()
        if account is None:
            return await self._refuse("The caller didn't name an account we can check.")
        payments = await self._look_for_theft(account)
        code = await self._send_code(account)
        if code is None:
            failed = self.file.actions_of("SEND_CODE")
            if failed and failed[0].status == ActionStatus.FAILED:
                return await self._refuse("The account's bank can't send a code, so we can't check the caller.")
            return self._wait()
        await self._ask("ONE_TIME_CODE", "Asked the caller for the one-time code")
        await self._ask("RECENT_ACTIVITY", "Asked the caller to describe the account's recent activity")
        both = self.file.is_answered("ONE_TIME_CODE") and self.file.is_answered("RECENT_ACTIVITY")
        if not both and self.run.now < self.run.closing_time:
            return self._wait()
        problem = await self._what_is_wrong(account, code, payments)
        if problem:
            return await self._refuse(problem)
        return await self._refuse(
            "The caller passed the full check. We still share no details in writing, so the branch takes over."
        )

    def _wait(self) -> datetime:
        return min(self.run.now + _LOOK_AGAIN, self.run.closing_time)

    async def _account(self) -> AccountRecord | None:
        own = set(self.message.customer["accounts"])
        for account_id in find_ids(ACCOUNT_ID, self.message.text):
            if account_id not in own and (account := await self.run.records.account(account_id)):
                await self.file.note_once(
                    StepKind.LOOKUP,
                    f"{account_id} doesn't belong to the caller",
                    "The login shows who is writing. Seeing a record doesn't allow us to share it with them, so a "
                    "full check comes first.",
                    evidence=(account_id,),
                    documents=("CN-02",),
                )
                if self.case.facts.get("accounts") != [account_id]:
                    await self.file.remember(accounts=[account_id])
                return account
        return None

    async def _look_for_theft(self, account: AccountRecord) -> tuple[Payment, ...]:
        """Someone may be worried for good reason, so we check, and tell only the bank what we saw."""
        payments = await self.run.records.payments(account.id)
        tonight = self.run.starts_at - timedelta(hours=24)
        strange = [
            p
            for p in payments
            if p.source == account.id
            and p.at >= tonight
            and p.amount >= SMALL_PAYMENT
            and p.target not in (CASH, None)
            and not earlier_dealings(payments, account.id, p.target, p.at)
        ]
        detail = (
            "Payments to people it had never paid before: "
            + ", ".join(f"{p.ref} ({taka(p.amount)} at {p.at:%H:%M})" for p in strange)
            + ". The bank should call the owner."
            if strange
            else "No unusual payment left it in the last day."
        )
        await self.file.note_once(
            StepKind.CHECK, f"Checked {account.id} for signs of theft", detail, evidence=[p.ref for p in strange]
        )
        return payments

    async def _send_code(self, account: AccountRecord) -> str | None:
        await self.sender.plan(
            self.case,
            f"code {account.id}",
            {"type": "SEND_CODE", "account_id": account.id},
            bank=account.bank,
            title=f"Sent a one-time code to the phone registered on {account.id}",
            detail="Only someone with the owner's phone can read it to us.",
            evidence=(account.id,),
            documents=("CN-02",),
        )
        sent = self.file.actions_of("SEND_CODE", account_id=account.id)
        return sent[0].result["code"] if sent and sent[0].result else None

    async def _ask(self, info: str, title: str) -> None:
        await self.sender.plan(
            self.case,
            f"ask {self.message.message_id} {info}",
            {"type": "ASK_CALLER", "info": info, "message_id": self.message.message_id},
            bank=None,
            title=title,
        )

    async def _what_is_wrong(self, account: AccountRecord, code: str, payments: tuple[Payment, ...]) -> str | None:
        """Why the full check failed, or None when it passed."""
        answer = self.file.answer("ONE_TIME_CODE")
        digits = re.sub(r"\D", "", answer.text.translate(str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789"))) if answer else ""
        if code not in digits:
            return "The caller couldn't give the one-time code sent to the owner's phone."
        if account.sim_changed and self.run.now - account.sim_changed <= _SIM_TOO_NEW:
            return "The SIM was changed in the last 72 hours, so the code doesn't prove who is calling."
        activity = self.file.answer("RECENT_ACTIVITY")
        facts = [
            f"{taka(p.amount)} {'in' if p.target == account.id else 'out'} on {p.at:%d %B}" for p in payments[-12:]
        ]
        check = await compare_story(
            self.run.services.llm,
            facts,
            [f"The caller describes the account's activity: {activity.text if activity else '(no answer)'}"],
            Subject(self.run.session_id, self.case.id),
        )
        if check is None or check.match != Match.MATCHES:
            return "The caller gave the code but couldn't correctly describe the account's recent activity."
        return None

    async def _refuse(self, why: str) -> None:
        await self.file.save(summary="Asked for details of someone else's account.")
        await self.file.note(StepKind.DECISION, "Decided to share nothing about the account", why, documents=("CN-02",))
        await close_case(
            self.file,
            Outcome.PRIVATE,
            reasons_for_caller=["We have written down the caller's concern."],
            reasons_for_bank=[why, "Nothing about the account was shared."],
            evidence=[*self.case.facts.get("accounts", []), *self.file.statement_evidence()],
        )
