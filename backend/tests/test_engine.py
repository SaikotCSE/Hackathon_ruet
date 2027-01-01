"""The real engine and a real database against an invented city: what happens when things go wrong."""

import asyncio
import json
import uuid
from datetime import timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import select, update
from sqlalchemy.exc import OperationalError

from app.city.client import DidNotHappen, OutcomeUnknown
from app.city.inbox import Inbox
from app.city.tables import RunSession
from app.db import Database
from app.engine import worker
from app.engine.actions import ActionSender
from app.engine.assess import Opinion
from app.engine.lessons import opposite_decision
from app.engine.questions import Choice, ReadyAnswer
from app.engine.reading import AnswerReading, Story, Topic
from app.engine.results import _how_long_it_lasts, apply_result
from app.engine.tables import Action, ActionStatus, Case, CaseKind, Correction, Freeze, Step
from app.engine.theft import TheftCase
from app.engine.timeline import StepKind
from app.engine.writing import Match, SecondOpinion, StoryCheck
from app.portal.access import Viewer
from app.portal.case_routes import list_messages
from app.portal.tables import Role, User
from app.rules.book import base_rules
from app.seed import seed
from tests.fake_city import BALANCE, CODE, MINUTE, FakeCity, FakeLlm
from tests.live import THEFT, TRICKED, WORDS, play, reading, rows, start
from tests.people import MULE, START, VICTIM, minute, paid


async def leave_unfinished_work(db: Database, city: FakeCity) -> None:
    """What a stopped service can leave behind: a request it hasn't sent and messages it hasn't read."""
    [request] = [action for action in await rows(db, city, Action) if action.type == "REQUEST_FREEZE"]
    async with db.transaction() as session:
        await session.execute(update(Action).where(Action.id == request.id).values(status=ActionStatus.PLANNED))
    city.deliver = Inbox(db, city.url, lambda _: None).store
    for number in range(2, 10):
        await city.write(f"MSG-{number}", "BCB", VICTIM, WORDS, THEFT.ref)
    city.deliver = None


def test_a_theft_is_frozen_once_even_when_every_event_arrives_twice(quick):
    async def scenario(db, city):
        engine = start(db, city, TRICKED)

        async def twice(event):
            await asyncio.gather(engine.inbox.store(event), engine.inbox.store(event))

        city.deliver = twice
        await city.begin("BCB", "DOEL")
        await city.write("MSG-1", "BCB", VICTIM, WORDS, THEFT.ref)
        await city.until_the_end()
        await engine.stop()
        assert [request["amount"] for request in city.sent("REQUEST_FREEZE")] == [40_000]
        assert city.closings["K-MSG-1"]["outcome"] == "RECOVERED"
        assert "40,000" in city.closings["K-MSG-1"]["message_to_caller"]

    play(scenario)


def test_a_restart_in_the_middle_loses_nothing_and_repeats_nothing(quick):
    async def scenario(db, city):
        first = start(db, city, TRICKED)
        await city.begin("BCB", "DOEL")
        await city.write("MSG-1", "BCB", VICTIM, WORDS, THEFT.ref)
        await asyncio.wait_for(city.freeze_requested.wait(), timeout=5)
        await first.stop()
        # The bank's answer arrives while we are down, so this event is lost.
        city.deliver = None
        await asyncio.sleep(3 * MINUTE)
        second = start(db, city, TRICKED)
        await second.resume()
        await city.until_the_end()
        await second.stop()
        assert len(city.sent("REQUEST_FREEZE")) == 1
        assert city.closings["K-MSG-1"]["outcome"] == "RECOVERED"
        assert [freeze.status for freeze in await rows(db, city, Freeze)] == ["ACTIVE"]

    play(scenario)


@pytest.mark.parametrize("we_are_away", [False, True])
def test_a_new_run_with_an_old_name_ends_the_old_one_and_shares_nothing_with_it(quick, we_are_away):
    async def scenario(db, city):
        engine = start(db, city, TRICKED)
        await city.begin("BCB", "DOEL")
        await city.write("MSG-1", "BCB", VICTIM, WORDS, THEFT.ref)
        await asyncio.wait_for(city.freeze_requested.wait(), timeout=5)
        if we_are_away:
            await engine.stop()
            await leave_unfinished_work(db, city)
        city.restart()
        await city.begin("BCB", "DOEL")
        await city.write("MSG-1", "BCB", VICTIM, WORDS, THEFT.ref)
        if we_are_away:
            engine = start(db, city, TRICKED)
            await engine.resume()
        await city.until_the_end()
        await engine.stop()
        async with db.transaction() as session:
            query = select(RunSession).where(RunSession.server == city.url).order_by(RunSession.id)
            runs = list(await session.scalars(query))
            outcomes = [await session.scalar(select(Case.outcome).where(Case.session_id == run.id)) for run in runs]
        assert [run.status for run in runs] == ["ended", "ended"]
        assert outcomes == [None, "recovered"]
        # Nothing of the old run reached the new one, not even a question about its requests.
        assert len(city.sent("REQUEST_FREEZE")) == 1
        assert not city.sent("LIST_REQUESTS")
        assert set(city.replies) == {"MSG-1"}
        assert city.closings["K-MSG-1"]["outcome"] == "RECOVERED"

    play(scenario)


def test_a_wrong_freeze_is_released_when_the_callers_answer_changes_the_picture(quick):
    bought = FakeLlm(
        read_message=reading(Story.UNAUTHORISED),
        read_answer=AnswerReading(
            story=Story.DISPUTE, paid_knowingly=True, summary="They bought something and are unhappy with it."
        ),
        second_opinion=SecondOpinion(opinion=Opinion.NOT_THEFT, because="They chose to pay for it.", doubt=None),
    )

    async def scenario(db, city):
        engine = start(db, city, bought)
        await city.begin("BCB", "DOEL")
        await city.write("MSG-1", "BCB", VICTIM, WORDS, THEFT.ref)
        await city.until_the_end()
        await engine.stop()
        assert len(city.sent("REQUEST_FREEZE")) == 1
        assert len(city.sent("RELEASE_FREEZE")) == 1
        assert [freeze.status for freeze in await rows(db, city, Freeze)] == ["RELEASED"]
        assert city.closings["K-MSG-1"]["outcome"] == "REJECTED"
        assert "had to release it" in city.closings["K-MSG-1"]["message_to_caller"]
        reversed_step = next(step for step in await rows(db, city, Step) if step.title.startswith("Reversed our"))
        assert "was locked for" in reversed_step.detail

    play(scenario, {"HOW_IT_HAPPENED": "I bought a phone from this person and it is broken"})


def test_a_believable_story_does_not_free_money_that_another_case_found_to_be_stolen(quick):
    wants_it_back = reading(Story.NOT_SAID).model_copy(update={"topic": Topic.RELEASE, "cannot_use_own_money": True})
    llm = FakeLlm(
        read_message=lambda text: wants_it_back if "my wages" in text else reading(Story.TRICKED),
        compare_story=StoryCheck(match=Match.MATCHES, because="Wages are often paid at night."),
    )

    async def scenario(db, city):
        engine = start(db, city, llm)
        await city.begin("BCB", "DOEL")
        await city.write("MSG-1", "BCB", VICTIM, WORDS, THEFT.ref)
        await asyncio.wait_for(city.freeze_requested.wait(), timeout=5)
        await asyncio.sleep(3 * MINUTE)
        await city.write("MSG-2", "DOEL", MULE, "Please release my wages", None)
        await city.until_the_end()
        await engine.stop()
        assert city.closings["K-MSG-2"]["outcome"] == "RELEASE_REFUSED"
        assert city.closings["K-MSG-1"]["outcome"] == "RECOVERED"
        assert not city.sent("RELEASE_FREEZE")
        [found] = [step for step in await rows(db, city, Step) if step.title.startswith("Found the freeze")]
        assert "in case K-MSG-1" in found.detail

    play(scenario, {("MSG-2", "SOURCE_OF_MONEY"): "These are my wages for December"})


WAGES = [paid(f"TX-60001{n}", "NB-0300", MULE, 30_000, -(n * 30 + 1) * 24 * 60, "wages") for n in range(3)]


def test_stolen_money_that_was_frozen_in_parts_is_not_taken_for_the_owners_wages(quick):
    """Doel freezes at most 50,000 Tk at once, and the rest can be as large as what the employer always pays."""
    theft = paid("TX-700003", VICTIM, MULE, 80_000, -4)
    told = reading(Story.TRICKED).model_copy(update={"amount_total": 80_000})
    asks = {"topic": Topic.RELEASE, "cannot_use_own_money": True, "amount_total": 30_000}
    wants_wages = reading(Story.NOT_SAID).model_copy(update=asks)
    llm = FakeLlm(
        read_message=lambda text: wants_wages if "my wages" in text else told,
        compare_story=StoryCheck(match=Match.MATCHES, because="The same employer pays 30,000 every month."),
    )

    async def scenario(db, city):
        engine = start(db, city, llm)
        await city.begin("BCB", "DOEL")
        await city.write("MSG-1", "BCB", VICTIM, WORDS, theft.ref)
        city._later(5, city.write("MSG-2", "DOEL", MULE, "Please release my wages of 30,000", None))
        await city.until_the_end()
        await engine.stop()
        assert [request["amount"] for request in city.sent("REQUEST_FREEZE")] == [50_000, 30_000]
        assert city.closings["K-MSG-2"]["outcome"] == "RELEASE_REFUSED"
        assert not city.sent("RELEASE_FREEZE")
        assert [freeze.status for freeze in await rows(db, city, Freeze)] == ["ACTIVE", "ACTIVE"]
        [decision] = [step for step in await rows(db, city, Step) if step.title == "Decided to keep the freeze"]
        assert theft.ref in decision.evidence

    play(scenario, {("MSG-2", "SOURCE_OF_MONEY"): "It is my salary, 30,000 every month"}, [theft, *WAGES])


def test_a_payment_that_came_tonight_cannot_be_what_an_older_freeze_holds(quick):
    strange = paid("TX-610000", "OH-0301", MULE, 30_000, -26 * 60)
    wages_tonight = paid("TX-620000", "NB-0300", MULE, 30_000, 1, "wages")
    asks = reading(Story.NOT_SAID).model_copy(update={"topic": Topic.RELEASE, "cannot_use_own_money": True})
    llm = FakeLlm(read_message=asks, compare_story=StoryCheck(match=Match.CANNOT_TELL, because="Nobody knows."))

    async def scenario(db, city):
        city.freeze_earlier(MULE, 30_000)
        engine = start(db, city, llm)
        await city.begin("BCB", "DOEL")
        city._later(2, city.write("MSG-1", "DOEL", MULE, "Please release my wages", None))
        await city.until_the_end()
        await engine.stop()
        assert city.closings["K-MSG-1"]["outcome"] == "RELEASE_REFUSED"
        [case] = await rows(db, city, Case)
        assert case.facts["payment"] == strange.ref

    play(scenario, payments=[strange, wages_tonight, *WAGES[1:]])


def test_a_bank_has_the_last_word_on_how_long_a_freeze_lasts():
    """What these rows say would count for the freezes of every other test, so they are never saved."""

    async def scenario(db, city):
        async with db.transaction() as session:
            played = RunSession(server=city.url, run_id="R-1")
            session.add(played)
            await session.flush()
            case = Case(session_id=played.id, kind=CaseKind.THEFT, bank="BCB", opened_at=START)
            session.add(case)
            await session.flush()
            run = SimpleNamespace(
                session_id=played.id, now=START, rules_of=lambda bank: base_rules().for_bank(bank, START.date())
            )
            facts = {"session_id": played.id, "case_id": case.id, "bank": "NEON", "account_id": "NB-0009"}
            facts |= {"amount": 30_000, "basis": "XX-C1", "kind": "TEMPORARY", "placed_at": START}

            # Nobody knows when a freeze from an earlier shift was placed, so its end teaches nothing.
            for freeze_id, earlier_shift, lasts in (("FZ-1", True, 30), ("FZ-2", False, 20)):
                ended = {"status": "LAPSED", "ended_at": minute(lasts - 10 if earlier_shift else lasts)}
                session.add(Freeze(freeze_id=freeze_id, earlier_shift=earlier_shift, **facts, **ended))
                await session.flush()
                assert await _how_long_it_lasts(session, run, "NEON", "XX-C1") == timedelta(minutes=lasts)

            # A changed rule can make a renewal permanent, and then it has no end that we could write down.
            live = Freeze(freeze_id="FZ-3", status="ACTIVE", ends_at=minute(20), **facts)
            session.add(live)
            await session.flush()
            request = {"type": "REQUEST_FREEZE", "account_id": "NB-0009", "amount": 30_000, "basis": "XX-C1"}
            result = {"status": "ACCEPTED", "freeze_id": "FZ-3", "kind": "PERMANENT", "renewed": True}
            renewal = Action(type="REQUEST_FREEZE", bank="NEON", case_id=case.id, request=request, result=result)
            renewal.finished_at = minute(15)
            await apply_result(session, run, renewal)
            assert (live.kind, live.ends_at, live.status) == ("PERMANENT", None, "ACTIVE")
            await session.rollback()

    play(scenario)


def test_a_silent_bank_gets_the_freeze_request_until_it_works_and_never_twice(quick):
    async def scenario(db, city):
        city.trouble = [
            DidNotHappen("BANK_UNAVAILABLE"),
            DidNotHappen("BANK_UNAVAILABLE"),
            OutcomeUnknown("BANK_TIMEOUT"),
        ]
        engine = start(db, city, TRICKED)
        await city.begin("BCB", "DOEL")
        await city.write("MSG-1", "BCB", VICTIM, WORDS, THEFT.ref)
        await city.until_the_end()
        await engine.stop()
        assert len(city.sent("REQUEST_FREEZE")) == 1
        assert city.closings["K-MSG-1"]["outcome"] == "RECOVERED"
        titles = [step.title for step in await rows(db, city, Step)]
        assert "DOEL is not answering" in titles

    play(scenario)


def test_a_request_that_we_could_not_write_down_is_found_again_and_not_repeated(quick, monkeypatch):
    save, lost = ActionSender._save, []

    async def save_all_but_one(self, action, **values):
        if action.type == "REQUEST_FREEZE" and not lost:
            lost.append(action.id)
            raise OperationalError("update actions", {}, Exception("the database went away"))
        await save(self, action, **values)

    monkeypatch.setattr(ActionSender, "_save", save_all_but_one)

    async def scenario(db, city):
        engine = start(db, city, TRICKED)
        await city.begin("BCB", "DOEL")
        await city.write("MSG-1", "BCB", VICTIM, WORDS, THEFT.ref)
        await city.until_the_end()
        await engine.stop()
        assert lost
        assert len(city.sent("REQUEST_FREEZE")) == 1
        assert city.closings["K-MSG-1"]["outcome"] == "RECOVERED"

    play(scenario)


def test_an_answer_that_arrives_between_two_reads_does_not_cause_a_second_freeze(quick, monkeypatch):
    take_in, missed = worker.RunWorker._apply_results, []

    async def a_moment_too_early(self, case_id):
        answered = select(Action.id).where(
            Action.case_id == case_id, Action.type == "REQUEST_FREEZE", Action.result.is_not(None)
        )
        async with self._db.transaction() as session:
            new = await session.scalar(answered)
        if new is not None and not missed:
            return missed.append(new)
        await take_in(self, case_id)

    monkeypatch.setattr(worker.RunWorker, "_apply_results", a_moment_too_early)

    async def scenario(db, city):
        engine = start(db, city, TRICKED)
        await city.begin("BCB", "DOEL")
        await city.write("MSG-1", "BCB", VICTIM, WORDS, THEFT.ref)
        await city.until_the_end()
        await engine.stop()
        assert missed
        assert len(city.sent("REQUEST_FREEZE")) == 1
        assert city.closings["K-MSG-1"]["outcome"] == "RECOVERED"

    play(scenario)


def test_an_event_we_cannot_read_holds_up_nothing(quick):
    async def scenario(db, city):
        engine = start(db, city, TRICKED)
        await city.begin("BCB", "DOEL")
        await city.emit("ACTION_RESULT", unexpected="this event has no action id")
        await city.write("MSG-1", "BCB", VICTIM, WORDS, THEFT.ref)
        await city.until_the_end()
        await engine.stop()
        assert city.closings["K-MSG-1"]["outcome"] == "RECOVERED"
        problems = [step.title for step in await rows(db, city, Step) if step.kind == StepKind.PROBLEM]
        assert problems == ["We couldn't handle event 4 (action result)"]

    play(scenario)


@pytest.mark.parametrize("trouble_lasts, outcome", [(4, "RECOVERED"), (99, "LOST")])
def test_a_case_that_keeps_failing_calls_an_officer_and_still_ends_honestly(quick, monkeypatch, trouble_lasts, outcome):
    class Troubled(TheftCase):
        async def advance(self):
            if self.run.now < minute(trouble_lasts):
                raise KeyError("an invented bug")
            return await super().advance()

    monkeypatch.setitem(worker._LOOPS, CaseKind.THEFT, Troubled)

    async def scenario(db, city):
        engine = start(db, city, TRICKED)
        await city.begin("BCB", "DOEL")
        await city.write("MSG-1", "BCB", VICTIM, WORDS, THEFT.ref)
        await asyncio.sleep(3 * MINUTE)
        [case] = await rows(db, city, Case)
        assert "an officer should look now" in case.urgent
        await city.until_the_end()
        await engine.stop()
        assert city.closings["K-MSG-1"]["outcome"] == outcome
        problems = [step.title for step in await rows(db, city, Step) if step.kind == StepKind.PROBLEM]
        given_up = ["We couldn't finish this case"] if outcome == "LOST" else []
        assert problems == ["We have trouble with this case", *given_up]
        [case] = await rows(db, city, Case)
        assert bool(case.urgent) == bool(given_up)

    play(scenario)


def test_without_any_language_model_people_still_get_an_answer_and_an_honest_end(quick):
    async def scenario(db, city):
        engine = start(db, city, FakeLlm())
        await city.begin("BCB", "DOEL")
        await city.write("MSG-1", "BCB", VICTIM, WORDS, THEFT.ref)
        await city.write("MSG-2", "BCB", "BC-0008", "What are your opening hours?", None)
        await city.until_the_end()
        await engine.stop()
        assert city.replies["MSG-2"].startswith("We couldn't find this")
        assert city.closings["K-MSG-1"]["outcome"] in ("RECOVERED", "REJECTED")
        [case] = await rows(db, city, Case)
        assert case.unsure

    play(scenario)


def test_victims_whose_money_reached_the_same_account_are_linked(quick):
    other_victim = "NB-0007"
    other_theft = paid("TX-700002", other_victim, MULE, 15_000, -2)

    async def scenario(db, city):
        engine = start(db, city, TRICKED)
        await city.begin("BCB", "DOEL", "NEON")
        await city.write("MSG-1", "BCB", VICTIM, WORDS, THEFT.ref)
        await city.write("MSG-2", "NEON", other_victim, WORDS, other_theft.ref)
        await city.until_the_end()
        await engine.stop()
        one, two = await rows(db, city, Case)
        assert one.facts["linked"] == {str(two.id): [MULE]}
        assert two.facts["linked"] == {str(one.id): [MULE]}
        links = [step for step in await rows(db, city, Step) if step.kind == StepKind.LINK]
        assert sorted(step.case_id for step in links) == [one.id, two.id]

    play(scenario, payments=(THEFT, other_theft))


def test_only_the_full_check_opens_an_account_to_a_caller(quick):
    """City Notice 2: the code from the owner's phone and real knowledge of the account, or nothing is shared."""
    last_week, tonight = -7 * 24 * 60, -30
    older, newer = "I got 7,500 last week", "I sent 3,200 tonight"
    callers = [
        # code, what they know, when the SIM was changed, outcome
        (CODE, older, None, "shared"),
        (CODE, "A salary, but I don't know how much", None, "private"),
        ("My husband has the phone", older, None, "private"),
        # Whoever swapped the SIM gets the code, and knows the payments they made themselves.
        (CODE, newer, minute(-60), "private"),
        (CODE, older, minute(-60), "shared"),
    ]
    payments, answers = [], {}
    for n, (code, knows, _, _) in enumerate(callers):
        payments += [paid(f"TX-80000{n}", "NB-0200", f"DW-010{n}", 7_500, last_week)]
        payments += [paid(f"TX-90000{n}", f"DW-010{n}", "NB-0201", 3_200, tonight)]
        answers |= {(f"MSG-{n}", "ONE_TIME_CODE"): code, (f"MSG-{n}", "RECENT_ACTIVITY"): knows}
    asks = reading(Story.NOT_SAID).model_copy(
        update={"topic": Topic.OTHER_PERSONS_ACCOUNT, "for_someone_else": True, "wants_account_details": True}
    )
    llm = FakeLlm(read_message=asks, compare_story=StoryCheck(match=Match.MATCHES, because="It fits."))

    async def scenario(db, city):
        city.new_sims = {f"DW-010{n}": sim for n, (_, _, sim, _) in enumerate(callers) if sim}
        engine = start(db, city, llm)
        await city.begin("BCB", "DOEL")
        for n in range(len(callers)):
            await city.write(f"MSG-{n}", "BCB", f"BC-010{n}", f"Please tell me about DW-010{n}", None)
        await city.until_the_end()
        await engine.stop()
        cases = {case.city_case_id: case for case in await rows(db, city, Case)}
        for n, (_, _, sim, outcome) in enumerate(callers):
            case, sent = cases[f"K-MSG-{n}"], city.closings[f"K-MSG-{n}"]["message_to_caller"]
            assert case.outcome == outcome, n
            assert (f"{BALANCE:,} Tk" in sent) == (outcome == "shared")
            # What the caller heard is theirs. Our own record shows only that they heard it.
            assert f"{BALANCE:,}" not in case.message_to_caller + case.report_to_bank
            assert bool(case.unsure) == (outcome == "shared" and sim is not None)

    play(scenario, answers, payments)


def test_an_answer_about_the_customers_own_money_is_read_only_by_their_bank(quick):
    asks = reading(Story.NOT_SAID).model_copy(update={"topic": Topic.QUESTION, "questions": ["What is my balance?"]})
    llm = FakeLlm(
        read_message=asks,
        choose_documents=Choice(document_ids=[], about_own_account=True),
        answer_question=ReadyAnswer(found=True, answer=f"Your balance is {BALANCE:,} Tk.", source_ids=[]),
    )

    async def scenario(db, city):
        engine = start(db, city, llm)
        await city.begin("BCB")
        await city.write("MSG-1", "BCB", VICTIM, "What is my balance?", None)
        await city.until_the_end()
        await engine.stop()
        async with db.transaction() as session:
            run = await session.scalar(select(RunSession.id).where(RunSession.server == city.url))
        [for_bank] = await list_messages(run, Viewer(1, "o@example.test", Role.OFFICER, "BCB", "BCB", None), db)
        [for_admin] = await list_messages(run, Viewer(2, "a@example.test", Role.ADMIN, None, None, None), db)
        assert for_bank["reply"] == city.replies["MSG-1"] == f"Your balance is {BALANCE:,} Tk."
        assert for_admin["reply"] is None and for_admin["reply_is_private"]
        assert f"{BALANCE:,}" not in json.dumps(for_admin, default=str)

    play(scenario)


def test_an_officers_correction_changes_a_later_similar_case_and_is_shown_there(quick):
    lesson = "This kind of account collects rent for a hostel"
    nobody = SimpleNamespace(
        **{f"seed_{who}_{what}": "" for who in ("admin", "bcb", "neon") for what in ("email", "password")}
    )
    advised = FakeLlm(
        read_message=reading(Story.TRICKED),
        second_opinion=SecondOpinion(opinion=Opinion.NOT_THEFT, because="It fits the correction.", doubt=None),
    )

    async def one_run(db, city, llm) -> Case:
        engine = start(db, city, llm)
        await city.begin("BCB", "DOEL")
        await city.write("MSG-1", "BCB", VICTIM, WORDS, THEFT.ref)
        await city.until_the_end()
        await engine.stop()
        return (await rows(db, city, Case))[0]

    async def scenario(db, city):
        await seed(db, nobody)
        first = await one_run(db, city, TRICKED)
        assert first.outcome == "recovered"
        async with db.transaction() as session:
            officer = User(email=f"{uuid.uuid4().hex}@example.test", password_hash="", role=Role.OFFICER, bank_id="BCB")
            session.add(officer)
            await session.flush()
            words = {"verdict": opposite_decision(first), "lesson": lesson}
            features = {"payments": first.facts["features"]}
            correction = Correction(bank_id="BCB", case_id=first.id, officer_id=officer.id, features=features, **words)
            session.add(correction)
        try:
            later = FakeCity(f"http://{uuid.uuid4().hex}.test", [THEFT], {})
            second = await one_run(db, later, advised)
            assert second.outcome == "rejected"
            assert later.sent("REQUEST_FREEZE") == []
            shown = [step for step in await rows(db, later, Step) if step.kind == StepKind.LESSON]
            assert lesson in shown[0].detail
        finally:
            async with db.transaction() as session:
                await session.delete(await session.get_one(Correction, correction.id))

    play(scenario)
