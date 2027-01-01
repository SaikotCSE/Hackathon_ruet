from datetime import date, datetime

from app.db import CITY_TIMEZONE
from app.engine.questions import _calendar, _in_right_letters, _when
from app.engine.reading import Language
from app.rules.book import document_from_event, documents_for_answers, library


def test_a_document_that_was_announced_but_has_not_started_says_so():
    upcoming = max(library(), key=lambda doc: doc.effective)
    before = upcoming.effective.replace(day=max(1, upcoming.effective.day - 1))
    found = documents_for_answers(upcoming.issuer, before)
    assert upcoming in found
    assert "starts only on" in _when(upcoming, datetime(before.year, before.month, before.day, tzinfo=CITY_TIMEZONE))


def test_a_document_that_was_replaced_is_never_used_for_an_answer():
    today = date(2027, 1, 1)
    for doc in library():
        if doc.replaces and doc.effective <= today:
            assert doc.replaces not in {found.id for found in documents_for_answers(doc.issuer, today)}


def test_a_document_that_arrives_during_a_run_is_used_from_then_on():
    sent = {
        "id": "XX-9",
        "issuer": "BCB",
        "title": "New",
        "issued": "2027-01-01",
        "effective": "2027-01-01",
        "body": "New",
    }
    added = [document_from_event(sent, "XX-8")]
    assert documents_for_answers("BCB", date(2027, 1, 1), frozenset({"XX-8"}), added)[0].id == "XX-9"


def test_the_coming_week_is_written_out_because_models_guess_weekdays():
    text = _calendar(datetime(2027, 3, 10, 22, 5, tzinfo=CITY_TIMEZONE))
    assert text.startswith("It is Wednesday 10 March 2027, 22:05.")
    assert "Sunday 14 March" in text


def test_answers_must_use_the_letters_that_the_customer_used():
    assert _in_right_letters("Apnar branch kal khola.", Language.BANGLISH)
    assert not _in_right_letters("আপনার শাখা কাল খোলা।", Language.BANGLISH)
    assert _in_right_letters("আপনার শাখা কাল খোলা।", Language.BANGLA)
