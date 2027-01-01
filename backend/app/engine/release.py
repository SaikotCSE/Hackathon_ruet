"""One pass over a request to lift a freeze.

Thieves ask for this too, so owning the account is never enough: the records must support the
customer's explanation of where the money came from (every bank's manual, section on releases).
"""

from datetime import datetime, timedelta

from sqlalchemy import select, update

from app.city.records import AccountRecord
from app.engine.actions import ActionSender
from app.engine.casefile import LIVE, CaseFile
from app.engine.closing import Outcome, close_case
from app.engine.lessons import find_lessons, release_features
from app.engine.signs import earlier_dealings, usual_month
from app.engine.tables import Case, CaseKind, Correction, Freeze
from app.engine.timeline import StepKind, add_step, taka
from app.engine.trace import CASH, Payment
from app.engine.writing import Match, compare_story
from app.llm.recorder import Subject
from app.rules.model import Evidence

_LOOK_AGAIN = timedelta(minutes=2)
_BUSINESS = {"BUSINESS", "AGENT"}


class ReleaseCase:
    def __init__(self, file: CaseFile, sender: ActionSender) -> None:
        self.file = file
        self.run = file.run
        self.case = file.case
        self.sender = sender
        self.message = file.main_message

    async def advance(self) -> datetime | None:
        freeze, account = await self._find_freeze()
        if freeze is None:
            await close_case(self.file, Outcome.NO_FREEZE, evidence=[])
            return None
        await self._ask("SOURCE_OF_MONEY", "Asked where the frozen money came from")
        payment = await self._frozen_payment(freeze, account)
        if not self.file.is_answered("SOURCE_OF_MONEY") and self.run.now < self.run.closing_time:
            return min(self.run.now + _LOOK_AGAIN, self.run.closing_time)
        decision = self.case.facts.get("release") or await self._decide(freeze, account, payment)
        if not decision["release"]:
            await self._refuse(freeze, decision)
            return None
        return await self._release(freeze, account, payment, decision)

    async def _find_freeze(self) -> tuple[dict | None, AccountRecord | None]:
        """The freeze the customer means: the one with the amount they name, or else the largest."""
        known = self.case.facts.get("freeze")
        claimed = (self.message.reading or {}).get("amount_total")
        frozen: list[tuple[dict, AccountRecord]] = []
        for account_id in self.message.customer["accounts"]:
            account = await self.run.records.account(account_id)
            if account is None:
                continue
            if known and known["account_id"] == account_id:
                return known, account
            frozen += [(freeze, account) for freeze in account.freezes if freeze["status"] in LIVE]
        if not frozen:
            await self.file.note_once(
                StepKind.LOOKUP, "Found no frozen money", "None of the caller's accounts has an active freeze."
            )
            return None, None
        freeze, account = max(frozen, key=lambda pair: (pair[0]["amount"] == claimed, pair[0]["amount"]))
        await self.file.remember(freeze=freeze, accounts=[account.id])
        ours = await self._our_freeze(freeze["freeze_id"])
        await self._save_earlier_freeze(freeze, account, ours)
        await self.file.note(
            StepKind.LOOKUP,
            f"Found the freeze on {account.id}",
            f"{taka(freeze['amount'])} is frozen under {freeze['basis']}. The login proves that the account is the "
            "caller's, but owning it is not a reason to release the money."
            + (" We placed this freeze ourselves tonight." if ours else " It is from before this shift."),
            evidence=(account.id,),
            documents=(freeze["basis"],) if freeze["basis"] else (),
        )
        return freeze, account

    async def _our_freeze(self, freeze_id: str) -> Freeze | None:
        async with self.run.services.db.transaction() as session:
            return await session.scalar(
                select(Freeze).where(Freeze.session_id == self.run.session_id, Freeze.freeze_id == freeze_id)
            )

    async def _save_earlier_freeze(self, freeze: dict, account: AccountRecord, ours: Freeze | None) -> None:
        if ours is not None:
            return
        async with self.run.services.db.transaction() as session:
            session.add(
                Freeze(
                    session_id=self.run.session_id,
                    case_id=self.case.id,
                    freeze_id=freeze["freeze_id"],
                    bank=account.bank,
                    account_id=account.id,
                    amount=freeze["amount"],
                    basis=freeze["basis"] or "",
                    kind=freeze["kind"],
                    status=freeze["status"],
                    placed_at=self.run.starts_at,
                    earlier_shift=True,
                )
            )

    async def _ask(self, info: str, title: str) -> None:
        await self.sender.plan(
            self.case,
            f"ask {self.message.message_id} {info}",
            {"type": "ASK_CALLER", "info": info, "message_id": self.message.message_id},
            bank=None,
            title=title,
        )

    async def _frozen_payment(self, freeze: dict, account: AccountRecord) -> Payment | None:
        """The payment that the freeze holds: the newest one in with that amount, or a larger one."""
        arrivals = [p for p in await self.run.records.payments(account.id) if p.target == account.id]
        exact = [p for p in arrivals if p.amount == freeze["amount"]]
        larger = [p for p in arrivals if p.amount > freeze["amount"]]
        return (exact or larger or [None])[-1]

    async def _decide(self, freeze: dict, account: AccountRecord, payment: Payment | None) -> dict:
        facts, regular, business, stolen = await self._weigh(freeze, account, payment)
        claims = [f"Message: {self.message.text}"]
        claims += [f"{s.info.lower().replace('_', ' ')}: {s.text}" for s in self.file.statements if s.text]
        features = release_features(regular, business, stolen)
        lessons = await find_lessons(self.run, self.case, CaseKind.RELEASE, {self.case.bank}, features)
        advice = [
            f"In a similar case the right answer was to {c.verdict.replace('_', ' ')}: {c.lesson}" for c in lessons
        ]
        subject = Subject(self.run.session_id, self.case.id)
        check = await compare_story(self.run.services.llm, facts, claims, subject, advice)
        contradicted = check is not None and check.match == Match.CONTRADICTS
        first = release = (regular or business) and not stolen and not contradicted
        if lessons and check is not None and not stolen:
            # A correction tips the scales, but only if the story also fits the records, or doesn't.
            wanted = lessons[0].verdict == "release"
            release = check.match == Match.MATCHES if wanted != first else first
        await self._write_down_lessons(lessons, first, release)
        unsure = None
        if check is None:
            unsure = "No language model was available to compare the caller's words with the records."
        elif not release and check.match == Match.CANNOT_TELL:
            unsure = (
                "The records neither prove nor disprove the caller's story. Proof from the sender could change this."
            )
        decision = {"release": release, "facts": facts, "because": check.because if check else "", "unsure": unsure}
        async with self.run.services.db.transaction() as session:
            ref = payment.ref if payment else None
            await self.file.remember(session, release=decision, payment=ref, features=[features])
            await self.file.save(
                session,
                unsure=unsure,
                summary=f"{taka(freeze['amount'])} frozen in {account.id}. "
                + ("The records support releasing it." if release else "The records don't support releasing it."),
            )
            add_step(
                session,
                self.run,
                StepKind.DECISION,
                "Decided to release the money" if release else "Decided to keep the freeze",
                "\n".join([*facts, decision["because"]]),
                case_id=self.case.id,
                evidence=[account.id, *([payment.ref] if payment else []), *self.file.statement_evidence()],
                documents=self._release_documents(account.bank),
                unsure=unsure,
            )
        return decision

    async def _write_down_lessons(self, lessons: list[Correction], first: bool, final: bool) -> None:
        for lesson in lessons:
            effect = (
                "With it, we changed our decision."
                if first != final
                else "We looked again with it in mind, and the records still support our decision."
            )
            await self.file.note_once(
                StepKind.LESSON,
                "Used an officer's correction",
                f"About a similar case an officer wrote: “{lesson.lesson}” {effect}",
                about_bank=lesson.bank_id,
            )

    async def _weigh(
        self, freeze: dict, account: AccountRecord, payment: Payment | None
    ) -> tuple[list[str], bool, bool, bool]:
        """Facts in words, and the three that decide: a regular sender, a business, a theft report."""
        if payment is None:
            return [f"No payment of {taka(freeze['amount'])} or more came into {account.id}."], False, False, False
        history = await self.run.records.payments(account.id)
        sender = payment.source or "an account we can't see"
        earlier = [
            p
            for p in earlier_dealings(history, account.id, sender, payment.at)
            if p.target == account.id and p.amount >= 0.5 * payment.amount
        ]
        months = {f"{p.at:%Y-%m}" for p in earlier}
        regular = len(months) >= 2 and sender != CASH
        note = f" with the note “{payment.memo}”" if payment.memo else " without a note"
        facts = [
            f"The frozen money is {payment.ref}: {taka(payment.amount)} from {sender} on {payment.at:%d %B}{note}."
        ]
        if regular:
            facts.append(
                f"The same sender paid this account similar amounts in {len(months)} earlier month(s): "
                + ", ".join(f"{taka(p.amount)} on {p.at:%d %B}" for p in earlier[-4:])
                + "."
            )
        else:
            facts.append("This sender had not paid this account regularly before.")
        usual = usual_month(account, f"{payment.at:%Y-%m}")
        facts.append(f"The account usually receives about {taka(usual)} a month.")
        facts += _regular_income(history, account.id, payment)
        source = await self.run.records.account(sender) if payment.source and sender != CASH else None
        if source and source.owner:
            words = " ".join(s.text for s in self.file.statements) + " " + self.message.text
            named = any(len(word) > 3 and word.lower() in words.lower() for word in source.owner.split())
            kind = source.type.lower()
            facts.append(
                f"The sender is a {kind} account. The caller "
                + ("named its owner correctly." if named else "did not name its owner.")
            )
        business = account.type.upper() in _BUSINESS and payment.amount <= usual
        if business:
            facts.append("The account is a working business, and this payment fits its usual income.")
        stolen = await self._reported_stolen(payment)
        if stolen:
            facts.append("This payment carries money that someone reported stolen tonight.")
        return facts, regular, business, stolen

    async def _reported_stolen(self, payment: Payment) -> bool:
        async with self.run.services.db.transaction() as session:
            others = await session.scalars(
                select(Case.facts).where(Case.session_id == self.run.session_id, Case.id != self.case.id)
            )
            for facts in others:
                hops = (facts.get("trace") or {}).get("hops", [])
                if payment.ref in facts.get("refs", []) or any(hop["ref"] == payment.ref for hop in hops):
                    return True
        return False

    def _release_documents(self, bank: str) -> list[str]:
        rules = self.run.rules_of(bank).documents
        return [doc.id for doc in rules if doc.release_needs][:1] + ["CN-02"]

    async def _refuse(self, freeze: dict, decision: dict) -> None:
        await close_case(
            self.file,
            Outcome.RELEASE_REFUSED,
            amount=freeze["amount"],
            reasons_for_bank=[_what_was_frozen(freeze), *decision["facts"], decision["because"], "The freeze stays."],
            evidence=[freeze["account_id"], *self._payment_id(), *self.file.statement_evidence()],
        )

    def _payment_id(self) -> list[str]:
        ref = self.case.facts.get("payment")
        return [ref] if ref else []

    async def _release(
        self, freeze: dict, account: AccountRecord, payment: Payment | None, decision: dict
    ) -> datetime | None:
        requests = self.file.actions_of("RELEASE_FREEZE", freeze_id=freeze["freeze_id"])
        last = requests[-1] if requests else None
        if last is not None and (last.result or {}).get("status") == "ACCEPTED":
            await self._mark_released(freeze["freeze_id"], "The records support the owner's explanation.")
            await close_case(
                self.file,
                Outcome.RELEASED,
                amount=freeze["amount"],
                reasons_for_bank=[
                    _what_was_frozen(freeze),
                    *decision["facts"],
                    decision["because"],
                    f"{account.bank} released the money under {self._release_documents(account.bank)[0]}.",
                ],
                evidence=last.request["evidence"],
            )
            return None
        if last is not None and last.result is None and last.error is None:
            return self.run.now + _LOOK_AGAIN
        everything = {
            Evidence.ACCOUNT_CHECK: [account.id],
            Evidence.TRACE: [payment.ref] if payment else [],
            Evidence.STATEMENT: self.file.statement_evidence(),
        }
        needed = self.run.rules_of(account.bank).release_needs if last is None else set(everything)
        evidence = [ref for kind, ids in everything.items() if kind in needed for ref in ids]
        if len(requests) >= 2 or self.run.now >= self.run.closing_time:
            await self.file.save(unsure=f"{account.bank} did not accept the release, so the freeze is still there.")
            await self._refuse(freeze, decision)
            return None
        await self.sender.plan(
            self.case,
            f"release {freeze['freeze_id']} #{len(requests) + 1}",
            {
                "type": "RELEASE_FREEZE",
                "freeze_id": freeze["freeze_id"],
                "reason": " ".join(decision["facts"][:2]),
                "evidence": evidence,
            },
            bank=account.bank,
            title=f"Asked {account.bank} to release {taka(freeze['amount'])} in {account.id}",
            detail="The records support the owner's explanation.",
            evidence=evidence,
            documents=self._release_documents(account.bank),
        )
        return self.run.now + _LOOK_AGAIN

    async def _mark_released(self, freeze_id: str, why: str) -> None:
        """Also in the theft case that placed the freeze, where this is a decision being reversed."""
        async with self.run.services.db.transaction() as session:
            freeze = await session.scalar(
                select(Freeze).where(Freeze.session_id == self.run.session_id, Freeze.freeze_id == freeze_id)
            )
            if freeze is None or freeze.status == "RELEASED":
                return
            await session.execute(
                update(Freeze).where(Freeze.id == freeze.id).values(status="RELEASED", ended_at=self.run.now)
            )
            if freeze.case_id != self.case.id:
                minutes = int((self.run.now - freeze.placed_at).total_seconds() // 60)
                add_step(
                    session,
                    self.run,
                    StepKind.DECISION,
                    f"Reversed our freeze on {freeze.account_id}",
                    f"We believed this was stolen money. {why} {taka(freeze.amount)} was locked for {minutes} minutes.",
                    case_id=freeze.case_id,
                    evidence=(freeze.account_id,),
                    about_bank=freeze.bank,
                )


def _regular_income(history, account_id: str, frozen: Payment) -> list[str]:
    """Other senders who pay this account every month, such as an employer."""
    by_sender: dict[str, list[Payment]] = {}
    for payment in history:
        if (
            payment.target == account_id
            and payment.at < frozen.at
            and payment.source not in (CASH, None, frozen.source)
        ):
            by_sender.setdefault(payment.source, []).append(payment)
    lines = []
    for sender, payments in by_sender.items():
        typical = max(p.amount for p in payments)
        similar = [p for p in payments if p.amount >= 0.8 * typical]
        if len({f"{p.at:%Y-%m}" for p in similar}) >= 2 and typical >= 0.25 * frozen.amount:
            note = f" with the note “{similar[-1].memo}”" if similar[-1].memo else ""
            lines.append(
                f"Another account, {sender}, paid it about {taka(typical)} in {len(similar)} earlier payments{note}, "
                f"the last on {similar[-1].at:%d %B}."
            )
    return lines


def _what_was_frozen(freeze: dict) -> str:
    basis = f" under {freeze['basis']}" if freeze["basis"] else ""
    return f"{taka(freeze['amount'])} in the caller's own account {freeze['account_id']} was frozen{basis}."
