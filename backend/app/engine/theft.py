"""One pass over a theft case: gather what is known, decide, and carry out what follows.

Every pass starts from the database and the banks' records, so it doesn't matter whether the last
one ended a second ago or before a restart.
"""

import logging
from dataclasses import asdict
from datetime import datetime, timedelta

from app.city.client import CityError
from app.city.records import AccountRecord
from app.engine.actions import ActionSender
from app.engine.assess import Assessment, Opinion, Verdict, against_a_correction, assess
from app.engine.casefile import CaseFile
from app.engine.closing import Outcome, close_case
from app.engine.files import compare_with_records, read_attachments
from app.engine.lessons import find_lessons, theft_features
from app.engine.links import link_cases, other_trails
from app.engine.money import MoneyPlan, Proof, plan_account, plan_release
from app.engine.reading import FileKind, Story, read_answer
from app.engine.search import Found, claimed_ids, claimed_total, match_payments
from app.engine.signs import AccountCheck, Nature, check_account, earlier_dealings
from app.engine.tables import CaseKind, Correction, Freeze, Message, Statement
from app.engine.timeline import StepKind, counted, taka
from app.engine.trace import CASH, SMALL_PAYMENT, Payment, Trace, follow
from app.engine.writing import second_opinion
from app.llm.recorder import Subject
from app.llm.router import BRIEF
from app.rules.model import Evidence

log = logging.getLogger(__name__)

_LOOK_AGAIN = timedelta(minutes=2)
_GIVE_UP_ASKING = timedelta(minutes=15)
_MAX_ACCOUNTS = 25
_QUESTION_TITLES = {
    "HOW_IT_HAPPENED": "Asked the caller how it happened",
    "POLICE_REPORT": "Asked the caller for a police report (GD copy)",
    "TRANSACTION_ID": "Asked the caller for the payment's id",
    "AMOUNT_AND_TIME": "Asked the caller how much was taken, and when",
    "PAYMENT_PROOF": "Asked the caller for a receipt or the bank's SMS",
    "RECIPIENT": "Asked the caller who the money went to",
}


class TheftCase:
    def __init__(self, file: CaseFile, sender: ActionSender) -> None:
        self.file = file
        self.run = file.run
        self.case = file.case
        self.sender = sender
        self.accounts: dict[str, AccountRecord] = {}
        self.payments: dict[str, tuple[Payment, ...]] = {}
        self.checks: dict[str, AccountCheck] = {}
        self.features: dict[str, dict] = {}
        self.story = Story.NOT_SAID

    async def advance(self) -> datetime | None:
        """Returns the city time to look again, or None when the case is closed."""
        next_look = await self._work()
        # Last, because a model needs seconds for a file and nothing else should wait for that.
        await self._compare_files()
        return next_look

    async def _work(self) -> datetime | None:
        found = await self._find_payments()
        await self._hand_over(found)
        await self._ask_first_questions(found)
        if not found.payments:
            return await self._wait_or_give_up()
        assessments = await self._assess_all(found)
        stolen = [p for p in found.payments if assessments[p.ref].verdict == Verdict.THEFT]
        if not stolen:
            return await self._without_theft(found, assessments)
        trace = await self._follow(stolen)
        await self._write_down_trace(trace)
        await link_cases(self.file)
        plans = await self._act(trace)
        await self._give_back([f for f in self.file.live_freezes if not self._is_suspect(f.account_id, trace)])
        await self._set_flags(trace, plans, found, assessments)
        return await self._close_or_wait(trace, plans, stolen)

    # Gather

    async def _find_payments(self) -> Found:
        """Keep what an earlier pass found, and add to it when the caller remembers more."""
        file, records = self.file, self.run.records
        readings = [message.reading or {} for message in file.messages]
        answers = [s.text for s in file.statements if s.status == "AVAILABLE"]
        # Files that came with a message were read together with it. `_compare_files` checks them in the end.
        files = await read_attachments(file, [attached for s in file.statements for attached in s.attachments])
        named_ids = claimed_ids(
            [m.text for m in file.messages] + answers,
            [*self.case.facts.get("refs", []), *(m.transfer_ref for m in file.messages)]
            + [ref for said in (*readings, *files.values()) for ref in said.get("transfer_ids", [])],
        )
        own_accounts = set(self._own_accounts()) or await self._accounts_of_the_person_named()
        named, foreign = [], []
        for ref in named_ids:
            payment = await records.transfer(ref)
            if payment is not None:
                (named if await self._belongs_to_victim(payment, own_accounts) else foreign).append(payment)
        own_payments: dict[str, Payment] = {}
        for account_id in own_accounts:
            self.payments[account_id] = await records.payments(account_id)
            own_payments |= {payment.ref: payment for payment in self.payments[account_id]}
        found = match_payments(
            named,
            own_payments.values(),
            own_accounts,
            # More money can leave after the first message. The one that tells of it also names a sum.
            reported_at=max([file.main_message.at, *(m.at for m in file.messages if _names_a_sum(m))]),
            total=claimed_total(
                readings, [s.text for s in file.statements if s.info == "AMOUNT_AND_TIME"], files.values()
            ),
            count=max((said["payment_count"] for said in readings if said.get("payment_count")), default=None),
        )
        await compare_with_records(file, files)
        for payment in foreign:
            await file.note_once(
                StepKind.LOOKUP,
                f"{payment.ref} didn't leave an account of the person who reports it",
                "We don't act on someone else's payment without knowing that it was theirs.",
                evidence=(payment.ref,),
            )
        refs = [payment.ref for payment in found.payments]
        if refs and refs != self.case.facts.get("refs"):
            lines = [
                f"{p.ref}: {taka(p.amount)} from {p.source} to {p.target} at {p.at:%H:%M}." for p in found.payments
            ]
            await file.note(
                StepKind.LOOKUP,
                "Found the reported payment in the bank's records",
                " ".join([found.how, *lines]),
                evidence=refs,
                unsure=found.unsure,
            )
            await file.remember(refs=refs, accounts=sorted({p.source for p in found.payments}))
        return found

    async def _compare_files(self) -> None:
        """Files that came with a message were read only together with it, so a wrong receipt would go unnoticed.
        This reads each one by itself and compares it with the bank's records."""
        for attached in (attached for message in self.file.messages for attached in message.attachments):
            try:
                read = await read_attachments(self.file, [attached], BRIEF)
                await compare_with_records(self.file, read)
            except CityError as error:
                log.info("case %d: could not compare a file yet: %s", self.case.id, error.code)
                return
            if not read:
                return  # No model has time now. A later pass tries again.

    async def _hand_over(self, found: Found) -> None:
        """A relative may bank elsewhere. The case belongs to the bank of the person who lost the money."""
        before, owner = self.case.bank, self.file.owner_message
        bank = owner.bank if owner else found.payments[0].source_bank if found.payments else before
        if bank == before or bank not in self.run.connected_banks:
            return
        await self.file.save(bank=bank)
        await self.file.note(
            StepKind.LINK,
            f"{bank} has this case now",
            f"It began with a message from a customer of {before}, but the money belongs to a customer of {bank}.",
        )

    def _own_accounts(self) -> list[str]:
        owner = self.file.owner_message
        return owner.customer["accounts"] if owner else []

    async def _belongs_to_victim(self, payment: Payment, own_accounts: set[str]) -> bool:
        if payment.source in own_accounts:
            return True
        if self.file.owner_message is not None:
            return False
        # Only a relative has written so far. City Notice 2 lets anyone report a theft, so the payment
        # counts if it left the account of the person they named.
        return await self._is_of_the_person_named(payment.source)

    async def _accounts_of_the_person_named(self) -> set[str]:
        """Accounts that a relative gave us, if they belong to the person the relative writes about."""
        given = (self.file.main_message.reading or {}).get("account_ids", [])
        return {account_id for account_id in given if await self._is_of_the_person_named(account_id)}

    async def _is_of_the_person_named(self, account_id: str) -> bool:
        account = await self.run.records.account(account_id)
        named = (self.file.main_message.reading or {}).get("other_person") or ""
        return bool(account and account.owner and same_name(named, account.owner))

    # Ask

    async def _ask_first_questions(self, found: Found) -> None:
        """Everything a bank in the trail may want is asked at once, because each answer takes minutes."""
        questions = ["HOW_IT_HAPPENED"]
        if not found.payments:
            questions += ["TRANSACTION_ID", "AMOUNT_AND_TIME", "PAYMENT_PROOF"]
        elif found.unsure:
            questions.append("AMOUNT_AND_TIME")
        total = sum(payment.amount for payment in found.payments)
        if total and any(
            Evidence.POLICE_REPORT in self.run.rules_of(bank).everything_it_may_ask(total) for bank in _BANKS
        ):
            questions.append("POLICE_REPORT")
        for info in questions:
            await self._ask(info)

    async def _ask(self, info: str) -> None:
        message = self.file.main_message
        await self.sender.plan(
            self.case,
            f"ask {message.message_id} {info}",
            {"type": "ASK_CALLER", "info": info, "message_id": message.message_id},
            bank=None,
            title=_QUESTION_TITLES[info],
        )

    async def _wait_or_give_up(self) -> datetime | None:
        run = self.run
        asked = self.file.actions_of("ASK_CALLER")
        waited = asked and run.now - asked[0].planned_at >= _GIVE_UP_ASKING
        nothing_left = asked and not self.file.waiting_for and not self._answers_to_come()
        if (waited or nothing_left or run.now >= run.closing_time) and self.file.statements:
            await close_case(self.file, Outcome.NOT_FOUND)
            return None
        if run.now >= run.closing_time:
            await close_case(self.file, Outcome.NOT_FOUND)
            return None
        return min(run.now + _LOOK_AGAIN, run.closing_time)

    def _answers_to_come(self) -> bool:
        latest = {s.info: s.status for s in self.file.statements}
        return "LATER" in latest.values()

    # Decide

    async def _assess_all(self, found: Found) -> dict[str, Assessment]:
        own = set(self._own_accounts())
        self.story = await self._hear_story()
        results: dict[str, Assessment] = {}
        for payment in found.payments:
            check = await self._check_receiver(payment, found.payments)
            dealings = await self._earlier_dealings(payment)
            if dealings:
                # Someone who paid this account before should know whose it is.
                await self._ask("RECIPIENT")
            heard = self._has_heard("HOW_IT_HAPPENED", *(["RECIPIENT"] if dealings else []))
            arguments = {
                "from_own_account": payment.source in own,
                "story": self.story,
                "receiver": check,
                "dealings": dealings,
                "heard_story": heard,
            }
            result = first = assess(payment, **arguments)
            lessons = await self._find_lessons(payment, check, dealings)
            corrected = any(lesson.verdict != result.verdict for lesson in lessons) and result.verdict != Verdict.OPEN
            unclear = result.verdict == Verdict.OPEN or dealings or self.story == Story.DISPUTE
            if corrected or (heard and unclear):
                opinion = await self._second_opinion(payment, result, check, lessons)
                result = assess(payment, **arguments, opinion=opinion, corrected=corrected)
                if corrected and result.verdict == first.verdict:
                    result = against_a_correction(result)
            await self._write_down_lessons(payment, lessons, first, result)
            results[payment.ref] = result
        await self._write_down_decision(found.payments, results)
        return results

    async def _find_lessons(self, payment: Payment, check: AccountCheck, dealings: list[Payment]) -> list[Correction]:
        """What officers taught us about cases like this one."""
        features = self.features[payment.ref] = theft_features(check, dealings, self.story)
        banks = {self.case.bank, payment.target_bank}
        return await find_lessons(self.run, self.case, CaseKind.THEFT, banks, features)

    async def _write_down_lessons(
        self, payment: Payment, lessons: list[Correction], first: Assessment, final: Assessment
    ) -> None:
        for lesson in lessons:
            effect = (
                f"With it, our decision changed from {first.verdict} to {final.verdict}."
                if first.verdict != final.verdict
                else "We looked again with it in mind. The records still support our decision."
            )
            await self.file.note_once(
                StepKind.LESSON,
                f"Used an officer's correction on {payment.ref}",
                f"About a similar case an officer wrote: “{lesson.lesson}” {effect.replace('_', ' ')}",
                evidence=(payment.ref,),
                about_bank=lesson.bank_id,
            )

    def _has_heard(self, *questions: str) -> bool:
        """Waiting ends shortly before the run does, so a silent caller can't keep a case open."""
        return self.run.now >= self.run.closing_time or all(self.file.is_answered(info) for info in questions)

    async def _hear_story(self) -> Story:
        """What the caller says happened. An answer counts more than the first message, often written in panic."""
        first = Story((self.file.main_message.reading or {}).get("story", Story.NOT_SAID))
        answer = self.file.answer("HOW_IT_HAPPENED")
        if answer is None or not answer.text:
            return first
        if answer.reading is None:
            reading = await read_answer(self.run.services.llm, answer.text, Subject(self.run.session_id, self.case.id))
            if reading is None:
                return first
            await self._save_reading(answer, reading.model_dump(mode="json"))
        told = Story(answer.reading["story"])
        return first if told == Story.NOT_SAID else told

    async def _check_receiver(self, payment: Payment, reported: list[Payment]) -> AccountCheck:
        arrivals = [p for p in reported if p.target == payment.target]
        await self._look_at(payment.target)
        return await self._check(payment.target, arrivals)

    async def _look_at(self, account_id: str) -> None:
        self.accounts[account_id] = await self.run.records.account(account_id)
        self.payments[account_id] = await self.run.records.payments(account_id)

    async def _check(self, account_id: str, arrivals: list[Payment]) -> AccountCheck:
        others = await other_trails(self.run, self.case.id)
        account = self.accounts[account_id]
        ranges = self.run.rules_of(account.bank).ordinary_ranges(account.type, arrivals[0].at.date())
        season = next((entry for entry in ranges if entry.paid_on_to), None)
        check = check_account(
            account,
            self.payments[account_id],
            arrivals,
            also_named_in=sum(account_id in trail for trail in others.values()),
            phones_in_trail={a: r.phone for a, r in self.accounts.items() if r.phone},
            usual=next((entry for entry in ranges if not entry.paid_on_to), None),
            season=season,
            paid_on=await self._paid_on_to(season.paid_on_to, account_id, arrivals) if season else (),
        )
        self.checks[account_id] = check
        return check

    async def _paid_on_to(self, words: list[str], account_id: str, arrivals: list[Payment]) -> list[Payment]:
        """Payments from this account, since the money came, to somebody with one of these words in the name."""
        since = min(payment.at for payment in arrivals)
        found = []
        for payment in self.payments[account_id]:
            if payment.source == account_id and payment.at >= since and payment.target not in (None, CASH):
                receiver = await self.run.records.account(payment.target)
                if receiver and any(word in (receiver.owner or "").lower() for word in words):
                    found.append(payment)
        return found

    async def _earlier_dealings(self, payment: Payment) -> list[Payment]:
        history = self.payments.get(payment.source)
        if history is None:
            history = self.payments[payment.source] = await self.run.records.payments(payment.source)
        known = earlier_dealings(history, payment.source, payment.target, payment.at)
        # A bank that isn't connected hides the other account, and says only whether the two had dealt before.
        rows = (*history, *self.payments.get(payment.target, ()))
        return known or [row for row in rows if row.ref == payment.ref and row.dealt_before]

    async def _second_opinion(
        self, payment: Payment, result: Assessment, check: AccountCheck, lessons: list[Correction]
    ) -> Opinion | None:
        """Ask the model once for each state of the evidence, and remember its answer."""
        answers = [s for s in self.file.statements if s.status == "AVAILABLE"]
        key = "/".join([payment.ref, str(len(answers)), *(f"correction {lesson.id}" for lesson in lessons)])
        known = self.case.facts.get("opinions", {})
        if key in known:
            return Opinion(known[key])
        facts = [condition.reason for condition in result.conditions if condition.holds is not None]
        facts += [sign.text for sign in check.signs]
        claims = [f"First message: {self.file.main_message.text}"]
        claims += [f"Answer about {s.info.lower().replace('_', ' ')}: {s.text}" for s in answers]
        advice = [f"A similar case should have been judged {c.verdict.replace('_', ' ')}: {c.lesson}" for c in lessons]
        view = await second_opinion(
            self.run.services.llm, facts, claims, advice, Subject(self.run.session_id, self.case.id)
        )
        if view is None:
            # Without a model the careful choice is to say so and let the plain rules decide.
            return Opinion.CANNOT_TELL if self.file.is_answered("HOW_IT_HAPPENED") else None
        await self.file.remember(opinions={**known, key: view.opinion})
        await self.file.note(
            StepKind.CHECK,
            f"Second opinion on {payment.ref}: {view.opinion.replace('_', ' ').lower()}",
            view.because,
            evidence=(payment.ref,),
            unsure=view.doubt,
        )
        return view.opinion

    async def _write_down_decision(self, payments: list[Payment], results: dict[str, Assessment]) -> None:
        verdicts = {
            ref: {
                "verdict": result.verdict,
                "unsure": result.unsure,
                "conditions": [condition.as_dict() for condition in result.conditions],
            }
            for ref, result in results.items()
        }
        if verdicts == self.case.facts.get("verdicts"):
            return
        before = {ref: old["verdict"] for ref, old in self.case.facts.get("verdicts", {}).items()}
        await self.file.remember(verdicts=verdicts, features=list(self.features.values()))
        for payment in payments:
            result = results[payment.ref]
            if before.get(payment.ref) == result.verdict:
                continue
            titles = {
                Verdict.THEFT: f"Decided to treat {payment.ref} as theft",
                Verdict.NOT_THEFT: f"Decided that {payment.ref} is not theft",
                Verdict.HONEST_RECEIVER: f"Decided not to freeze the money from {payment.ref}",
                Verdict.OPEN: f"Not enough to decide about {payment.ref} yet",
            }
            marks = {True: "Yes", False: "No", None: "Not known"}
            detail = "\n".join(f"{marks[c.holds]}: {c.name}. {c.reason}" for c in result.conditions)
            evidence = [ref for condition in result.conditions for ref in condition.evidence]
            await self.file.note(
                StepKind.DECISION,
                titles[result.verdict],
                detail,
                evidence=evidence,
                documents=("CN-02", "CN-03"),
                unsure=result.unsure,
            )

    async def _without_theft(self, found: Found, assessments: dict[str, Assessment]) -> datetime | None:
        run = self.run
        verdicts = {result.verdict for result in assessments.values()}
        if Verdict.OPEN in verdicts and run.now < run.closing_time:
            return min(run.now + _LOOK_AGAIN, run.closing_time)
        if await self._give_back(self.file.live_freezes):
            return run.now + timedelta(minutes=1)
        refused = next((r for r in assessments.values() if r.verdict == Verdict.NOT_THEFT), None)
        outcome = Outcome.REJECTED if refused or Verdict.OPEN in verdicts else Outcome.SPENT
        await close_case(self.file, outcome, stolen=sum(p.amount for p in found.payments))
        return None

    # Follow the money

    async def _follow(self, stolen: list[Payment]) -> Trace:
        """Look up each account the money reached, until the trail has no unknown account left."""
        stops = set(self._own_accounts()) | {payment.source for payment in stolen}
        frozen: dict[str, list[tuple[datetime, int]]] = {}
        for freeze in self.file.live_freezes:
            frozen.setdefault(freeze.account_id, []).append((freeze.placed_at, freeze.amount))
        explored: dict[str, tuple[Payment, ...]] = {}
        while True:
            trace = follow(stolen, explored, stop_at=frozenset(stops), frozen=frozen)
            if not trace.unexplored or len(explored) >= _MAX_ACCOUNTS:
                return trace
            for account_id in sorted(trace.unexplored):
                await self._look_at(account_id)
                explored[account_id] = self.payments[account_id]
                arrivals = [hop.payment for hop in trace.holdings[account_id].arrivals]
                check = await self._check(account_id, arrivals)
                if check.nature == Nature.ORDINARY:
                    stops.add(account_id)

    async def _write_down_trace(self, trace: Trace) -> None:
        frozen = {f.account_id: 0 for f in self.file.live_freezes}
        for freeze in self.file.live_freezes:
            frozen[freeze.account_id] += freeze.amount
        picture = {
            "stolen": trace.stolen,
            "cashed_out": trace.cashed_out,
            "out_of_sight": trace.out_of_sight,
            "hops": [
                {
                    "ref": hop.payment.ref,
                    "at": hop.payment.at.isoformat(),
                    "from": hop.payment.source,
                    "from_bank": hop.payment.source_bank,
                    "to": hop.payment.target,
                    "to_bank": hop.payment.target_bank,
                    "amount": hop.payment.amount,
                    "stolen": hop.stolen,
                }
                for hop in trace.hops
            ],
            "accounts": {
                account_id: {
                    "bank": holding.bank,
                    "arrived": holding.arrived,
                    "remaining": holding.remaining,
                    "nature": self.checks[account_id].nature if account_id in self.checks else None,
                    "signs": [asdict(sign) for sign in self.checks[account_id].signs]
                    if account_id in self.checks
                    else [],
                }
                for account_id, holding in trace.holdings.items()
            },
        }
        before = self.case.facts.get("trace") or {}
        if picture == before:
            return
        await self.file.remember(trace=picture, trail=sorted(trace.holdings))
        if picture["hops"] == before.get("hops"):
            return
        for account_id, check in self.checks.items():
            if account_id in trace.holdings and check.signs:
                await self.file.note_once(
                    StepKind.CHECK,
                    f"Checked account {account_id}: {check.nature}",
                    " ".join(sign.text for sign in check.signs),
                    evidence=(account_id, *(ref for sign in check.signs for ref in sign.evidence)),
                    about_bank=check.bank,
                )
        await self.file.note(
            StepKind.TRACE,
            "Followed the money" if not before else "The money moved, so we followed it again",
            _trail_in_words(trace),
            evidence=[hop.payment.ref for hop in trace.hops],
        )

    # Act

    async def _act(self, trace: Trace) -> dict[str, MoneyPlan]:
        proof = Proof(tuple(self.file.statement_evidence()), await self._police_report(trace))
        plans = {}
        for account_id, holding in trace.holdings.items():
            check = self.checks.get(account_id)
            if check is None or check.nature == Nature.ORDINARY or holding.account in self._own_accounts():
                continue
            plan = plan_account(
                holding,
                self.accounts[account_id],
                self.run.rules_of(holding.bank),
                proof,
                self.file.actions,
                self.file.freezes,
                self.run.now,
            )
            plans[account_id] = plan
            if Evidence.POLICE_REPORT in plan.missing:
                # A rule that changed, or a refusal, can ask for what no rule asked for at the beginning.
                await self._ask("POLICE_REPORT")
            for planned in plan.actions:
                await self.sender.send(self.case, planned)
            asked_before = self.file.actions_of("REQUEST_FREEZE", account_id=account_id)
            title = "No further freeze request sent" if asked_before else "No freeze request sent"
            for reason in plan.blocked:
                await self.file.note_once(StepKind.DECISION, title, reason, about_bank=holding.bank)
            await self._watch(account_id, holding.remaining)
        return plans

    def _is_suspect(self, account_id: str, trace: Trace) -> bool:
        check = self.checks.get(account_id)
        return account_id in trace.holdings and not (check and check.nature == Nature.ORDINARY)

    async def _give_back(self, freezes: list[Freeze]) -> bool:
        """Undo freezes that we no longer believe in. True while a bank still has to answer."""
        for freeze in freezes:
            tries = self.file.actions_of("RELEASE_FREEZE", freeze_id=freeze.freeze_id)
            if any(action in self.file.waiting_for for action in tries):
                continue
            proof = {
                Evidence.ACCOUNT_CHECK: (freeze.account_id,),
                Evidence.TRACE: tuple(ref for ref in freeze.evidence if ref.startswith("TX-")),
                Evidence.STATEMENT: tuple(self.file.statement_evidence()),
            }
            why = (
                "What we learned since then doesn't support a theft, and an honest person's money may not stay frozen."
            )
            rules = self.run.rules_of(freeze.bank)
            planned = plan_release(freeze.freeze_id, freeze.account_id, freeze.amount, rules, proof, tries, why)
            if planned is None:
                await self.file.save(
                    unsure=f"{freeze.bank} refused to release {taka(freeze.amount)} that isn't stolen."
                )
            else:
                await self.sender.send(self.case, planned)
                return True
        waiting = any(a.type in ("REQUEST_FREEZE", "RELEASE_FREEZE") for a in self.file.waiting_for)
        return waiting and self.run.now < self.run.last_moment

    async def _watch(self, account_id: str, remaining: int) -> None:
        """Hear about payments out of an account while it still holds stolen money that isn't frozen."""
        secured = sum(f.amount for f in self.file.live_freezes if f.account_id == account_id)
        if remaining - secured < SMALL_PAYMENT:
            return
        watches = self.file.actions_of("WATCH_ACCOUNT", account_id=account_id)
        if watches:
            result = watches[-1].result
            if not result or datetime.fromisoformat(result["ends_at"]) > self.run.now:
                return
        bank = self.accounts[account_id].bank
        if bank not in self.run.connected_banks:
            return
        await self.sender.plan(
            self.case,
            f"watch {account_id} #{len(watches) + 1}",
            {"type": "WATCH_ACCOUNT", "account_id": account_id, "minutes": 30},
            bank=bank,
            title=f"Watching {account_id} for 30 minutes",
            detail="If the money moves on, we hear about it at once and follow it.",
            evidence=(account_id,),
        )

    async def _police_report(self, trace: Trace) -> tuple[str, ...]:
        """A report counts only if its payment and amount match the bank's records."""
        stolen = {hop.payment.ref: hop.payment.amount for hop in trace.hops if hop.depth == 0}
        asked_for = [f for s in self.file.statements if s.info == "POLICE_REPORT" for f in s.attachments]
        # People also send it unasked. Reading takes time, so a freeze waits for it only where a bank may want a report.
        may_be_wanted = any(
            Evidence.POLICE_REPORT in self.run.rules_of(holding.bank).everything_it_may_ask(holding.arrived)
            for holding in trace.holdings.values()
        ) or any((action.result or {}).get("reason") == "POLICE_REPORT_REQUIRED" for action in self.file.actions)
        files = await read_attachments(self.file, self.file.attachments if may_be_wanted else asked_for)
        for file_id, said in files.items():
            if said["kind"] != FileKind.POLICE_REPORT and file_id not in {f["id"] for f in asked_for}:
                continue
            named = [ref for ref in said["transfer_ids"] if ref in stolen]
            matches = named and (
                sum(stolen[ref] for ref in named) in said["amounts"]
                or all(stolen[ref] in said["amounts"] for ref in named)
            )
            if matches:
                await self.file.note_once(
                    StepKind.CHECK,
                    "The police report matches the bank's records",
                    f"It names {', '.join(named)} and the right amount.",
                    evidence=(file_id, *named),
                )
                return (file_id,)
            await self.file.note_once(
                StepKind.CHECK,
                "The police report doesn't match the bank's records",
                "Its payment or amount differs, so we don't send it as proof.",
                evidence=(file_id,),
                unsure="The caller may have sent the wrong report.",
            )
        return ()

    async def _save_reading(self, statement: Statement, reading: dict) -> None:
        """Each answer is read by a model once."""
        statement.reading = reading
        async with self.run.services.db.transaction() as session:
            (await session.get_one(Statement, statement.id)).reading = reading

    # Finish

    async def _set_flags(
        self, trace: Trace, plans: dict[str, MoneyPlan], found: Found, assessments: dict[str, Assessment]
    ) -> None:
        loose = self._loose_money(trace)
        temporary = [f for f in self.file.live_freezes if f.kind == "TEMPORARY" or f.status == "UNDER_REVIEW"]
        silent = sorted(set(self.run.bank_silent_since) & {h.bank for h in trace.holdings.values()})
        if silent:
            urgent = f"{', '.join(silent)} isn't answering, and stolen money is there."
        elif loose >= SMALL_PAYMENT:
            urgent = f"{taka(loose)} of stolen money can still move."
        elif temporary:
            urgent = f"{counted(len(temporary), 'freeze')} will end unless confirmed."
        else:
            urgent = None
        doubts = [found.unsure, *(result.unsure for result in assessments.values())]
        missing = set().union(*(plan.missing for plan in plans.values())) if plans else set()
        if missing:
            doubts.append("Still waiting for: " + ", ".join(sorted(m.replace("_", " ") for m in missing)) + ".")
        unsure = " ".join(dict.fromkeys(doubt for doubt in doubts if doubt)) or None
        summary = f"{taka(trace.stolen)} reported stolen. {taka(self._frozen_for_good())} permanently frozen."
        if (urgent, unsure, summary) != (self.case.urgent, self.case.unsure, self.case.summary):
            await self.file.save(urgent=urgent, unsure=unsure, summary=summary)

    def _loose_money(self, trace: Trace) -> int:
        """Stolen money that an account still holds, and that we neither froze nor gave back."""
        loose = 0
        for account_id, holding in trace.holdings.items():
            check = self.checks.get(account_id)
            if check and check.nature != Nature.ORDINARY:
                given_back = [f for f in self.file.freezes if f.status == "RELEASED"]
                settled = sum(f.amount for f in self.file.live_freezes + given_back if f.account_id == account_id)
                loose += max(0, holding.remaining - settled)
        return loose

    def _frozen_for_good(self) -> int:
        return sum(f.amount for f in self.file.live_freezes if f.kind == "PERMANENT" and f.status != "UNDER_REVIEW")

    async def _close_or_wait(self, trace: Trace, plans: dict[str, MoneyPlan], stolen: list[Payment]) -> datetime | None:
        run, file = self.run, self.file
        busy = bool(file.waiting_for) or any(plan.actions for plan in plans.values())
        undecided = [f for f in file.live_freezes if f.kind == "TEMPORARY" or f.status == "UNDER_REVIEW"]
        nothing_to_save = self._loose_money(trace) < SMALL_PAYMENT and not file.live_freezes
        if run.now >= run.closing_time and (not busy or run.now >= run.last_moment):
            settled = True
        else:
            # A live freeze keeps the case open: a rule change may still ask us to confirm it again.
            settled = nothing_to_save and not busy and not undecided
        if settled:
            frozen = self._frozen_for_good()
            outcome = Outcome.LOST if not frozen else Outcome.RECOVERED
            if frozen and frozen < trace.stolen:
                outcome = Outcome.PARTIAL
            await close_case(file, outcome, stolen=trace.stolen, frozen=frozen, trace=trace)
            return None
        next_look = run.now + (_LOOK_AGAIN if self._loose_money(trace) >= SMALL_PAYMENT or busy else 2 * _LOOK_AGAIN)
        if run.now < run.closing_time:
            renewals = [plan.renew_at for plan in plans.values() if plan.renew_at]
            return min(next_look, run.closing_time, *renewals)
        return run.now + timedelta(minutes=1)


_BANKS = ("BCB", "DOEL", "NEON", "OHB", "SKY")


def _names_a_sum(message: Message) -> bool:
    return bool((message.reading or {}).get("amount_total"))


def _trail_in_words(trace: Trace) -> str:
    lines = []
    for hop in trace.hops:
        payment = hop.payment
        where = "was taken out in cash" if payment.target == "CASH" else f"went to {payment.target or 'an account'}"
        bank = "" if payment.target == "CASH" else f" at {payment.target_bank}"
        lines.append(f"{payment.at:%H:%M}: {taka(hop.stolen)} from {payment.source} {where}{bank} ({payment.ref}).")
    still = [f"{taka(h.remaining)} is still in {a}." for a, h in trace.holdings.items() if h.remaining >= SMALL_PAYMENT]
    return "\n".join([*lines, *still])


def same_name(one: str, other: str) -> bool:
    """Names match when one contains every word of the other, so a first name alone is enough."""
    first, second = ({w for w in name.lower().replace(".", " ").split() if len(w) > 2} for name in (one, other))
    return bool(first and second) and (first <= second or second <= first)
