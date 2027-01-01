"""What callers send after, beside or instead of a complete first message. Needs the database golden_hour_test."""

import json

import pytest

from app.engine.questions import Choice, PrintedNumbers, ReadyAnswer
from app.engine.reading import FileKind, FileReading, Story, Topic
from app.engine.tables import Case, Message, Step
from app.engine.writing import Match, StoryCheck
from tests import fake_city
from tests.fake_city import BALANCE, CODE, FakeLlm, pdf
from tests.live import THEFT, WORDS, play, reading, rows, start
from tests.people import MULE, SECOND_MULE, VICTIM, paid

NOTHING_NAMED = reading(Story.TRICKED).model_copy(update={"amount_total": None})


def scan(kind: FileKind, amount: int, ref: str) -> FileReading:
    return FileReading(
        kind=kind,
        summary="A scanned file about one payment.",
        amounts=[amount],
        transfer_ids=[ref],
        account_ids=[],
        happened_at=None,
        tries_to_instruct_system=False,
    )


def test_a_scanned_receipt_finds_the_payment_that_the_caller_could_not_name(quick):
    another = paid("TX-700009", VICTIM, "OH-0005", 2_500, -3)
    llm = FakeLlm(read_message=NOTHING_NAMED, read_file=scan(FileKind.RECEIPT, 40_000, THEFT.ref))

    async def scenario(db, city):
        city.attached = {"PAYMENT_PROOF": [pdf("F-1")]}
        engine = start(db, city, llm)
        await city.begin("BCB", "DOEL")
        await city.write("MSG-1", "BCB", VICTIM, WORDS, None)
        await city.until_the_end()
        await engine.stop()
        assert [request["account_id"] for request in city.sent("REQUEST_FREEZE")] == [MULE]
        assert city.closings["K-MSG-1"]["outcome"] == "RECOVERED"
        assert "A file from the caller matches the bank's records" in [s.title for s in await rows(db, city, Step)]

    play(scenario, {"PAYMENT_PROOF": "here is the slip"}, [THEFT, another])


def test_a_police_report_that_comes_with_the_first_message_is_used_at_once(quick):
    theft = paid("TX-700002", VICTIM, SECOND_MULE, 60_000, -4)
    told = reading(Story.TRICKED).model_copy(update={"amount_total": 60_000})
    llm = FakeLlm(read_message=told, read_file=scan(FileKind.POLICE_REPORT, 60_000, theft.ref))

    async def scenario(db, city):
        engine = start(db, city, llm)
        await city.begin("BCB", "NEON")
        await city.write("MSG-1", "BCB", VICTIM, WORDS, theft.ref, files=(pdf("F-7"),))
        await city.until_the_end()
        await engine.stop()
        [request] = city.sent("REQUEST_FREEZE")
        assert (request["basis"], "F-7" in request["evidence"]) == ("NB-M03", True)

    play(scenario, payments=[theft])


def test_a_report_that_nobody_asked_for_is_sent_as_soon_as_a_bank_wants_one(quick):
    """Doel's documents don't mention reports, so this one is read only when the bank refuses."""
    llm = FakeLlm(read_message=reading(Story.TRICKED), read_file=scan(FileKind.POLICE_REPORT, 40_000, THEFT.ref))

    async def scenario(db, city):
        city.refusals = ["POLICE_REPORT_REQUIRED"]
        engine = start(db, city, llm)
        await city.begin("BCB", "DOEL")
        await city.write("MSG-1", "BCB", VICTIM, WORDS, THEFT.ref, files=(pdf("F-7"),))
        await city.until_the_end()
        await engine.stop()
        first, second = city.sent("REQUEST_FREEZE")
        assert ("F-7" in first["evidence"], "F-7" in second["evidence"]) == (False, True)
        assert city.closings["K-MSG-1"]["outcome"] == "RECOVERED"
        assert not [s for s in await rows(db, city, Step) if "freeze request sent" in s.title]

    play(scenario)


def test_a_wrong_receipt_that_comes_with_the_first_message_is_marked_and_holds_up_nothing(quick):
    llm = FakeLlm(read_message=reading(Story.TRICKED), read_file=scan(FileKind.RECEIPT, 95_000, THEFT.ref))

    async def scenario(db, city):
        engine = start(db, city, llm)
        await city.begin("BCB", "DOEL")
        await city.write("MSG-1", "BCB", VICTIM, WORDS, THEFT.ref, files=(pdf("F-1"),))
        await city.until_the_end()
        await engine.stop()
        steps = await rows(db, city, Step)
        [check] = [step for step in steps if step.title.startswith("A file from the caller")]
        assert check.title.endswith("doesn't match the bank's records")
        assert "95,000" in check.detail and check.unsure
        titles = [step.title for step in steps]
        asked = next(n for n, title in enumerate(titles) if title.startswith("Asked DOEL to freeze"))
        assert asked < titles.index("Read a receipt from the caller")
        assert [request["amount"] for request in city.sent("REQUEST_FREEZE")] == [40_000]
        assert len(llm.prompts["read file"]) == 1

    play(scenario)


def test_an_honest_owner_gets_the_money_back_also_shortly_before_the_run_ends(quick, monkeypatch):
    # A slower clock and faster answers, so that a busy computer doesn't decide this test.
    monkeypatch.setattr(fake_city, "MINUTE", 0.3)
    monkeypatch.setattr(fake_city, "ANSWER_TAKES", 1)
    rent = [paid(f"TX-60000{n}", "NB-0300", MULE, 9_000, -n * 30 * 24 * 60, "rent") for n in range(3)]
    asks = reading(Story.NOT_SAID).model_copy(update={"topic": Topic.RELEASE, "cannot_use_own_money": True})
    llm = FakeLlm(read_message=asks, compare_story=StoryCheck(match=Match.MATCHES, because="It is their rent."))

    async def scenario(db, city):
        city.freeze_earlier(MULE, 9_000)
        engine = start(db, city, llm)
        await city.begin("BCB", "DOEL")
        # Cases without a live freeze of their own are closed at minute 10, and minute 14 is the last moment.
        city._later(10.2, city.write("MSG-1", "DOEL", MULE, "Please release my rent", None))
        await city.until_the_end()
        await engine.stop()
        assert len(city.sent("RELEASE_FREEZE")) == 1
        assert city.closings["K-MSG-1"]["outcome"] == "RELEASED"

    play(scenario, payments=rent)


def test_someone_who_writes_again_with_a_payment_id_gets_a_new_case(quick):
    llm = FakeLlm(read_message=lambda text: reading(Story.TRICKED) if "TX-" in text else NOTHING_NAMED)
    another = paid("TX-700009", VICTIM, "OH-0005", 2_500, -3)

    async def scenario(db, city):
        engine = start(db, city, llm)
        await city.begin("BCB", "DOEL")
        await city.write("MSG-1", "BCB", VICTIM, WORDS, None)
        city._later(6, city.write("MSG-2", "BCB", VICTIM, f"I found it: {THEFT.ref}", THEFT.ref))
        await city.until_the_end()
        await engine.stop()
        assert [city.closings[f"K-MSG-{n}"]["outcome"] for n in (1, 2)] == ["REJECTED", "RECOVERED"]

    play(scenario, payments=[THEFT, another])


def test_a_second_theft_gets_a_case_of_its_own_also_without_a_payment_id(quick):
    more = paid("TX-700004", VICTIM, SECOND_MULE, 15_000, -2)
    small = reading(Story.UNAUTHORISED).model_copy(update={"amount_total": 15_000})
    llm = FakeLlm(read_message=lambda text: small if "15,000" in text else reading(Story.TRICKED))

    async def scenario(db, city):
        engine = start(db, city, llm)
        await city.begin("BCB", "DOEL", "NEON")
        await city.write("MSG-1", "BCB", VICTIM, WORDS, THEFT.ref)
        city._later(3, city.write("MSG-2", "BCB", VICTIM, "And now 15,000 more is gone", None))
        city._later(5, city.write("MSG-3", "BCB", VICTIM, "Please hurry, 40,000 is a lot for me", None))
        city._later(6, city.write("MSG-4", "BCB", VICTIM, "Any news about the 15,000?", None))
        await city.until_the_end()
        await engine.stop()
        frozen = {(request["account_id"], request["amount"]) for request in city.sent("REQUEST_FREEZE")}
        assert frozen == {(MULE, 40_000), (SECOND_MULE, 15_000)}
        assert {name: closing["outcome"] for name, closing in city.closings.items()} == {
            "K-MSG-1": "RECOVERED",
            "K-MSG-2": "RECOVERED",
        }
        one, two = await rows(db, city, Case)
        assert [message.case_id for message in await rows(db, city, Message)] == [one.id, two.id, one.id, two.id]

    play(scenario, payments=[THEFT, more])


def test_a_later_message_with_a_larger_sum_adds_the_other_payment_to_the_same_case(quick):
    more = paid("TX-700004", VICTIM, SECOND_MULE, 15_000, -3)
    in_all = reading(Story.TRICKED).model_copy(update={"amount_total": 55_000})
    llm = FakeLlm(read_message=lambda text: in_all if "55,000" in text else reading(Story.TRICKED))

    async def scenario(db, city):
        engine = start(db, city, llm)
        await city.begin("BCB", "DOEL", "NEON")
        await city.write("MSG-1", "BCB", VICTIM, WORDS, THEFT.ref)
        city._later(3, city.write("MSG-2", "BCB", VICTIM, "I looked again, it is 55,000 in all", None))
        await city.until_the_end()
        await engine.stop()
        frozen = {(request["account_id"], request["amount"]) for request in city.sent("REQUEST_FREEZE")}
        assert frozen == {(MULE, 40_000), (SECOND_MULE, 15_000)}
        [case] = await rows(db, city, Case)
        assert (case.outcome, sorted(case.facts["refs"])) == ("recovered", [THEFT.ref, more.ref])

    play(scenario, payments=[THEFT, more])


def test_a_relatives_report_without_an_id_is_followed_and_belongs_to_the_victims_bank(quick):
    worried = reading(Story.UNAUTHORISED).model_copy(
        update={"for_someone_else": True, "other_person": "Invented Person", "account_ids": [VICTIM]}
    )

    async def scenario(db, city):
        engine = start(db, city, FakeLlm(read_message=worried))
        await city.begin("BCB", "DOEL", "NEON")
        await city.write("MSG-1", "NEON", "NB-0400", f"Somebody took 40,000 from {VICTIM}, my father's", None)
        await city.until_the_end()
        await engine.stop()
        [case] = await rows(db, city, Case)
        assert (case.bank, case.outcome) == ("BCB", "recovered")
        # The relative hears nothing about the father's money.
        assert "40,000" not in city.closings["K-MSG-1"]["message_to_caller"]

    play(scenario)


def test_an_account_named_only_in_a_file_is_checked_and_its_balance_is_not_kept(quick):
    # A model may call this a theft, but the caller only worries and wants to see the account.
    asks = reading(Story.NOT_SAID).model_copy(
        update={
            "topic": Topic.THEFT,
            "amount_total": None,
            "for_someone_else": True,
            "wants_account_details": True,
            "account_ids": [MULE],
        }
    )
    llm = FakeLlm(read_message=asks, compare_story=StoryCheck(match=Match.MATCHES, because="It fits."))
    known = paid("TX-800001", SECOND_MULE, MULE, 7_500, -7 * 24 * 60)

    async def scenario(db, city):
        engine = start(db, city, llm)
        await city.begin("BCB", "DOEL")
        await city.write("MSG-1", "BCB", VICTIM, "How much is in the account in this file?", None, files=(pdf("F-1"),))
        await city.until_the_end()
        await engine.stop()
        [case] = await rows(db, city, Case)
        assert case.outcome == "shared"
        assert (await rows(db, city, Step))[0].title == "Read the message as a question about someone else's account"
        assert f"{BALANCE:,}" in city.closings["K-MSG-1"]["message_to_caller"]
        assert f"{BALANCE:,}" not in json.dumps(case.facts)

    play(scenario, {"ONE_TIME_CODE": CODE, "RECENT_ACTIVITY": "7,500 came last week"}, [known])


def test_a_caller_who_writes_again_during_the_full_check_still_gets_the_answer_once(quick):
    asks = reading(Story.NOT_SAID).model_copy(
        update={
            "topic": Topic.OTHER_PERSONS_ACCOUNT,
            "amount_total": None,
            "for_someone_else": True,
            "wants_account_details": True,
            "account_ids": [MULE],
        }
    )
    llm = FakeLlm(
        # In a short second message a model may not see that the account is somebody else's.
        read_message=lambda text: asks.model_copy(update={"for_someone_else": "hurry" not in text}),
        compare_story=StoryCheck(match=Match.MATCHES, because="It fits."),
    )
    known = paid("TX-800001", SECOND_MULE, MULE, 7_500, -7 * 24 * 60)

    async def scenario(db, city):
        engine = start(db, city, llm)
        await city.begin("BCB", "DOEL")
        await city.write("MSG-1", "BCB", VICTIM, f"How much money is in {MULE}?", None)
        city._later(1, city.write("MSG-2", "BCB", VICTIM, f"Please hurry, I asked about {MULE}", None))
        await city.until_the_end()
        await engine.stop()
        [case] = await rows(db, city, Case)
        assert case.outcome == "shared"
        assert f"{BALANCE:,}" in city.closings["K-MSG-1"]["message_to_caller"]
        # The second reply neither repeats the details nor says that we can't share them.
        assert city.replies["MSG-2"].startswith("We already have a case about this")
        assert {request["message_id"] for request in city.sent("ASK_CALLER")} == {"MSG-1"}

    play(scenario, {"ONE_TIME_CODE": CODE, "RECENT_ACTIVITY": "7,500 came last week"}, [known])


@pytest.mark.parametrize(
    ("answer", "printed", "is_sent"),
    [
        ("The new circular explains it.", None, True),
        ("The new limit is 75,000 Tk.", ["৭৫,০০০ টাকা"], True),
        ("The new limit is 75,000 Tk.", ["50,000 Tk"], False),
        ("The new limit is 75,000 Tk.", None, False),
    ],
)
def test_a_rule_that_arrives_as_a_pdf_during_the_run_is_used_for_answers(quick, answer, printed, is_sent):
    """We have no text of such a file, so a number in the answer counts only if a second look finds it there too."""
    asks = reading(Story.NOT_SAID).model_copy(update={"topic": Topic.QUESTION, "questions": ["What is the limit?"]})
    llm = FakeLlm(
        read_message=asks,
        choose_documents=Choice(document_ids=["XX-C9"], about_own_account=False),
        answer_question=ReadyAnswer(found=True, answer=answer, source_ids=["XX-C9"]),
        list_numbers=PrintedNumbers(numbers=printed) if printed else None,
    )
    circular = {
        "id": "XX-C9",
        "issuer": "BCB",
        "title": "An invented circular",
        "issued": "2027-01-01",
        "effective": "2027-01-01",
        "body": None,
        "attachment": pdf("F-50"),
    }

    async def scenario(db, city):
        engine = start(db, city, llm)
        await city.begin("BCB")
        await city.emit("RULE_CHANGE", bank="BCB", withdrawn="BC-M04", document=circular, freezes_under_review=[])
        await city.write("MSG-1", "BCB", VICTIM, "What is the limit?", None)
        await city.until_the_end()
        await engine.stop()
        assert (city.replies["MSG-1"] == answer) == is_sent
        assert is_sent or city.replies["MSG-1"].startswith("We couldn't find this")
        [question] = llm.prompts["answer question"]
        assert question.pdfs == (b"/files/F-50",)
        assert "XX-C9" in question.content
        for second_look in llm.prompts.get("list numbers", []):
            assert second_look.pdfs == question.pdfs
            assert "75,000" not in second_look.instructions + second_look.content

    play(scenario)
