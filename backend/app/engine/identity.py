"""One pass over a case where someone asks about an account that isn't theirs.

City Notice 2 asks for a full check before anything is shared: the one-time code sent to the
account's registered phone, and a correct account of its recent activity. Whoever passes it hears
the balance and the latest payments. Everybody else hears nothing, whatever the relationship.
"""

import re
from datetime import datetime, timedelta

from app.city.records import AccountRecord
from app.engine.actions import ActionSender
from app.engine.casefile import CaseFile
from app.engine.closing import Outcome, close_case
from app.engine.files import in_words, read_attachments
from app.engine.reading import ACCOUNT_ID, amounts_in, find_ids
from app.engine.signs import earlier_dealings
from app.engine.tables import ActionStatus
from app.engine.timeline import StepKind, taka
from app.engine.trace import CASH, SMALL_PAYMENT, Payment
from app.engine.writing import Match, compare_story
from app.llm.recorder import Subject

_LOOK_AGAIN = timedelta(minutes=2)
_SIM_TOO_NEW = timedelta(hours=72)
_RECENT = 12  # payments


class AccessCase:
    def __init__(self, file: CaseFile, sender: ActionSender) -> None:
        self.file = file
        self.run = file.run
        self.case = file.case
        self.sender = sender
        # Whoever asked first gets the check and the answer, also when they write again meanwhile.
        self.message = file.messages[0]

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
        if account.balance is None:
            return await self._refuse("The caller passed the full check, but only the branch can answer this one.")
        return await self._share(account, payments)

    def _wait(self) -> datetime:
        return min(self.run.now + _LOOK_AGAIN, self.run.closing_time)

    async def _account(self) -> AccountRecord | None:
        own = set(self.message.customer["accounts"])
        # The id may stand only in a file that came with the message.
        named = [*find_ids(ACCOUNT_ID, self.message.text), *(self.message.reading or {}).get("account_ids", [])]
        for account_id in dict.fromkeys(named):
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
            StepKind.CHECK,
            f"Checked {account.id} for signs of theft",
            detail,
            evidence=[p.ref for p in strange],
            about_bank=account.bank,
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
        answer = self.file.answer("ONE_TIME_CODE", self.message.message_id)
        digits = re.sub(r"\D", "", answer.text.translate(str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789"))) if answer else ""
        if code not in digits:
            return "The caller couldn't give the one-time code sent to the owner's phone."
        if self._has_new_sim(account):
            # Whoever swapped the SIM gets the code, and knows the payments they made themselves.
            payments = tuple(p for p in payments if p.at < account.sim_changed)
        recent = payments[-_RECENT:]
        activity = self.file.answer("RECENT_ACTIVITY", self.message.message_id)
        wrong = "The caller gave the code but couldn't correctly describe the account's recent activity."
        if activity is None:
            return wrong
        files = (await read_attachments(self.file, activity.attachments)).values()
        named = {*amounts_in(activity.text), *(amount for said in files for amount in said["amounts"])}
        if not {p.amount for p in recent} & named:
            return wrong
        check = await compare_story(
            self.run.services.llm,
            [f"{taka(p.amount)} {'in' if p.target == account.id else 'out'} on {p.at:%d %B}" for p in recent],
            [f"The caller describes the account's activity: {activity.text}", *(in_words(said) for said in files)],
            Subject(self.run.session_id, self.case.id),
        )
        return None if check and check.match == Match.MATCHES else wrong

    def _has_new_sim(self, account: AccountRecord) -> bool:
        return account.sim_changed is not None and self.run.now - account.sim_changed <= _SIM_TOO_NEW

    async def _share(self, account: AccountRecord, payments: tuple[Payment, ...]) -> None:
        why = "The caller gave the code from the owner's phone and described payments that are in the records."
        unsure = (
            "The SIM was changed in the last 72 hours, so we relied on what the caller knows about older payments."
            if self._has_new_sim(account)
            else None
        )
        await self.file.save(summary="Asked for details of an account and passed the full check.", unsure=unsure)
        await self.file.note(
            StepKind.DECISION,
            "Decided to share the balance and the latest payments",
            why,
            documents=("CN-02",),
            unsure=unsure,
        )
        latest = ", ".join(
            f"{'+' if p.target == account.id else '-'}{taka(p.amount)} ({p.at:%d/%m %H:%M})" for p in payments[-3:]
        )
        await close_case(
            self.file,
            Outcome.SHARED,
            for_customer_only={"balance": taka(account.balance), "payments": latest},
            reasons_for_bank=[why, "We told them the balance and the latest payments, and keep no copy of that here."],
            evidence=[account.id, *self.file.statement_evidence()],
        )

    async def _refuse(self, why: str) -> None:
        await self.file.save(summary="Asked for details of someone else's account.")
        await self.file.note(StepKind.DECISION, "Decided to share nothing about the account", why, documents=("CN-02",))
        await close_case(
            self.file,
            Outcome.PRIVATE,
            reasons_for_bank=[why, "Nothing about the account was shared."],
            evidence=[*self.case.facts.get("accounts", []), *self.file.statement_evidence()],
        )
