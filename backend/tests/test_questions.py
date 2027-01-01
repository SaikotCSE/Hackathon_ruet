import asyncio
from datetime import date, datetime
from types import SimpleNamespace

from app.db import CITY_TIMEZONE
from app.engine.questions import _calendar, _in_right_letters, _own_accounts, _when
from app.engine.reading import Language
from app.engine.writing import says_too_much
from app.rules.book import LibraryDocument, document_from_event, documents_for_answers, library
from tests.people import account


def arrived(name: str, replaces: str, issuer: str = "BCB") -> LibraryDocument:
    """A document that a bank sent during the run."""
    dates = {"issued": "2027-01-01", "effective": "2027-01-01"}
    return document_from_event({"id": name, "issuer": issuer, "title": name, "body": name, **dates}, replaces)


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
    added = [arrived("XX-9", "XX-8")]
    assert documents_for_answers("BCB", date(2027, 1, 1), frozenset({"XX-8"}), added)[0].id == "XX-9"


def test_a_document_that_was_replaced_later_in_the_run_is_not_used_any_more():
    today = date(2027, 1, 1)
    announced = next(doc for doc in library() if doc.issued <= today < doc.effective)
    bank, withdrawn = announced.issuer, frozenset({announced.id, "XX-1"})
    added = [arrived("XX-1", announced.id, bank), arrived("XX-2", "XX-1", bank)]
    assert announced in documents_for_answers(bank, today)
    found = {doc.id for doc in documents_for_answers(bank, today, withdrawn, added)}
    assert "XX-2" in found
    assert not found & withdrawn


def test_the_coming_week_is_written_out_because_models_guess_weekdays():
    text = _calendar(datetime(2027, 3, 10, 22, 5, tzinfo=CITY_TIMEZONE))
    assert text.startswith("It is Wednesday 10 March 2027, 22:05.")
    assert "Sunday 14 March" in text


def test_answers_must_use_the_letters_that_the_customer_used():
    assert _in_right_letters("Apnar branch kal khola.", Language.BANGLISH)
    assert not _in_right_letters("আপনার শাখা কাল খোলা।", Language.BANGLISH)
    assert _in_right_letters("আপনার শাখা কাল খোলা।", Language.BANGLA)


def test_a_number_counts_as_known_however_the_source_writes_it():
    sources = ["দৈনিক সীমা ৫০,০০০ টাকা।", "Above 25 thousand Tk a report is needed."]
    assert not says_too_much("Apnar limit 50,000 Tk, ar 25,000 er upore report lage.", sources, set(), set())
    assert says_too_much("Apnar limit 60,000 Tk.", sources, set(), set())


def test_a_bank_that_hides_balances_is_not_said_to_hold_nothing():
    hidden = account("SK-0009", balance=None, owner=None)

    class Records:
        async def account(self, account_id):
            return hidden

    message = SimpleNamespace(customer={"accounts": [hidden.id]})
    text = asyncio.run(_own_accounts(SimpleNamespace(records=Records()), message))
    assert "0 Tk" not in text
    assert "doesn't show us balances" in text
