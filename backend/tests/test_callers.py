"""What callers send after, beside or instead of a complete first message. Needs the database golden_hour_test."""

import json

from app.engine.questions import Choice, ReadyAnswer
from app.engine.reading import FileKind, FileReading, Story, Topic
from app.engine.tables import Case, Step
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


def test_a_rule_that_arrives_as_a_pdf_during_the_run_is_used_for_answers(quick):
    asks = reading(Story.NOT_SAID).model_copy(update={"topic": Topic.QUESTION, "questions": ["What is the limit?"]})
    llm = FakeLlm(
        read_message=asks,
        choose_documents=Choice(document_ids=["XX-C9"], about_own_account=False),
        answer_question=ReadyAnswer(found=True, answer="The new circular explains it.", source_ids=["XX-C9"]),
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
        assert city.replies["MSG-1"] == "The new circular explains it."
        [question] = llm.prompts["answer question"]
        assert question.pdfs == (b"/files/F-50",)
        assert "XX-C9" in question.content

    play(scenario)
