import json
from datetime import date, datetime
from pathlib import Path

import pytest

from app.portal.document_routes import in_words
from app.rules.model import Evidence, FreezeRule, Requirement, RuleBook, RuleDocument, issuers_with_authority

KNOWLEDGE = Path(__file__).parents[1] / "knowledge"
TONIGHT = date(2027, 1, 1)
TRACE, CHECK, STATEMENT, POLICE, APPROVAL = (
    Evidence.TRACE,
    Evidence.ACCOUNT_CHECK,
    Evidence.STATEMENT,
    Evidence.POLICE_REPORT,
    Evidence.APPROVAL,
)


@pytest.fixture(scope="module")
def book() -> RuleBook:
    return RuleBook.model_validate_json((KNOWLEDGE / "rules.json").read_text())


@pytest.mark.parametrize(
    "bank, amount, have, basis, missing",
    [
        ("BCB", 100_000, {TRACE}, "BC-M04", set()),
        ("BCB", 100_001, {TRACE}, "BC-M04", {APPROVAL}),
        ("DOEL", 80_000, {TRACE}, "DW-C11", set()),
        ("NEON", 25_000, {TRACE}, "NB-M03", set()),
        ("NEON", 25_001, {TRACE, STATEMENT}, "NB-C14", set()),
        ("NEON", 25_001, {TRACE, STATEMENT, POLICE}, "NB-M03", set()),
        ("OHB", 500_000, {TRACE}, "OH-M05", {CHECK}),
        ("SKY", 9_000, {TRACE}, "SK-M01", {STATEMENT}),
    ],
)
def test_the_right_document_is_cited(book, bank, amount, have, basis, missing):
    choice = book.for_bank(bank, TONIGHT).choose_freeze(amount, have)
    assert (choice.basis, choice.missing) == (basis, missing)


def test_replaced_and_taken_over_rules_are_never_used(book):
    doel = book.for_bank("DOEL", TONIGHT)
    assert doel.freeze_rule("DW-M02") is None, "circular 11 took over its freezing section"
    assert doel.release_needs == {CHECK, STATEMENT}, "but its release section still applies"


def test_a_document_has_no_force_before_its_date(book):
    assert book.for_bank("NEON", date(2026, 11, 30)).freeze_rule("NB-C14") is None


def test_night_desk_opens_at_half_past_eleven(book):
    old_harbour = book.for_bank("OHB", TONIGHT)
    assert old_harbour.channel(datetime(2027, 1, 1, 23, 29)) is None
    assert old_harbour.channel(datetime(2027, 1, 1, 23, 30)) == "NIGHT"
    assert old_harbour.channel(datetime(2027, 1, 2, 5, 59)) == "NIGHT"
    assert book.for_bank("BCB", TONIGHT).channel(datetime(2027, 1, 1, 23, 45)) is None


def test_semester_circular_raises_the_student_range_until_it_ends(book):
    february = date(2027, 2, 1)
    for day, expected in ((TONIGHT, [60_000, 20_000]), (february, [20_000])):
        ranges = book.for_bank("NEON", day).ordinary_ranges("STUDENT", day)
        assert [entry.monthly_received for entry in ranges] == expected


def test_a_change_during_a_run_leaves_the_base_book_alone(book):
    stricter = RuleDocument(
        id="XX-C99",
        issuer="SKY",
        title="New rule",
        is_circular=True,
        effective=TONIGHT,
        freeze=FreezeRule(needs=[Requirement(evidence=TRACE), Requirement(evidence=POLICE)]),
    )
    changed = book.with_change("SK-M01", stricter)
    assert changed.for_bank("SKY", TONIGHT).choose_freeze(5_000, {TRACE}).basis == "XX-C99"
    assert book.for_bank("SKY", TONIGHT).choose_freeze(5_000, {TRACE}).basis == "SK-M01"


def test_only_official_issuers_count():
    library = json.loads((KNOWLEDGE / "library.json").read_text())
    official = {doc["id"] for doc in issuers_with_authority(library, {"BCB", "DOEL", "NEON", "OHB", "SKY"})}
    assert "FC-02" not in official
    assert {"CN-01", "BC-M04"} <= official


def test_an_officer_reads_the_rules_with_their_conditions(book):
    """What the documents page says must not promise more than the code does."""
    manual, fees, temporary = (
        next(doc for doc in book.documents if doc.id == i) for i in ("BC-M04", "NB-C16", "NB-C14")
    )
    assert any("an approval above 100,000 Tk" in line for line in in_words(manual))
    assert all("if the money goes on to a university or college" in line for line in in_words(fees))
    assert any("A freeze lasts 30 minutes" in line for line in in_words(temporary))
