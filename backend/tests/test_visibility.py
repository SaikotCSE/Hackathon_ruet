"""One invented case that crosses three banks, seen by everyone who may or may not see it."""

import json

import pytest

from app.engine.tables import Case, CaseKind, Freeze, Step
from app.engine.timeline import StepKind
from app.portal.access import Viewer
from app.portal.visibility import Place, eyes_of, place_of, why_visible
from tests.people import MULE, SECOND_MULE, VICTIM, minute

WORDS = "My money is gone, please help me"


def viewer(bank: str | None) -> Viewer:
    return Viewer(1, "someone@example.test", "officer" if bank else "admin", bank, bank, None)


def hop(ref, source, target, stolen=30_000):
    banks = {"BC": "BCB", "DW": "DOEL", "NB": "NEON"}
    return {
        "ref": ref,
        "at": minute(0).isoformat(),
        "from": source,
        "from_bank": banks[source[:2]],
        "to": target,
        "to_bank": banks[target[:2]],
        "amount": stolen,
        "stolen": stolen,
    }


def on_trail(bank, arrived, remaining):
    return {"bank": bank, "arrived": arrived, "remaining": remaining, "nature": "suspicious", "signs": [{"text": "x"}]}


CASE = Case(
    id=7,
    bank="BCB",
    summary=f"The customer lost money from {VICTIM}.",
    urgent=None,
    facts={
        "trace": {
            "stolen": 30_000,
            "cashed_out": 0,
            "out_of_sight": 0,
            "hops": [hop("TX-1", VICTIM, MULE), hop("TX-2", MULE, SECOND_MULE)],
            "accounts": {MULE: on_trail("DOEL", 30_000, 0), SECOND_MULE: on_trail("NEON", 30_000, 30_000)},
        }
    },
)
FREEZE = Freeze(
    freeze_id="FZ-1",
    case_id=7,
    bank="NEON",
    account_id=SECOND_MULE,
    amount=30_000,
    basis="NB-X1",
    kind="PERMANENT",
    status="ACTIVE",
    evidence=["TX-1", VICTIM],
    placed_at=minute(5),
)


def step(kind, title, detail="", evidence=(), about_bank=None, private=False) -> Step:
    values = {"documents": [], "unsure": None, "about_bank": about_bank, "private": private}
    return Step(id=1, at=minute(1), kind=kind, title=title, detail=detail, evidence=list(evidence), **values)


STEPS = [
    step(StepKind.MESSAGE, "Opened a case", WORDS, private=True),
    step(StepKind.DECISION, "Treated TX-1 as theft", "reasons", ["TX-1"]),
    step(StepKind.DECISION, "Treated TX-9 as theft", "another payment", ["TX-9"]),
    step(StepKind.ACTION, f"Asked NEON to freeze money in {SECOND_MULE}", about_bank="NEON"),
    step(StepKind.ACTION, f"Asked DOEL about {MULE}", about_bank="DOEL"),
    step(StepKind.CLOSED, "Closed the case", f"The report names {VICTIM}.", [VICTIM]),
]


def everything_shown_to(bank: str | None) -> str:
    person = viewer(bank)
    eyes = eyes_of(person, CASE, place_of(person, CASE, [FREEZE]))
    shown = [
        [eyes.step(one) for one in STEPS],
        eyes.freezes([FREEZE]),
        eyes.money_map(CASE, [FREEZE]),
        eyes.summary(CASE, [FREEZE]),
    ]
    return json.dumps(shown, default=str)


@pytest.mark.parametrize(
    ("bank", "place"),
    [
        ("BCB", Place.CUSTOMERS_BANK),
        ("NEON", Place.MONEY_BANK),
        ("DOEL", Place.MONEY_BANK),
        (None, Place.OPERATOR),
        ("OHB", None),
        ("SKY", None),
    ],
)
def test_only_banks_in_the_case_can_open_it(bank, place):
    assert place_of(viewer(bank), CASE, [FREEZE]) == place


def test_the_customers_bank_reads_everything_except_other_banks_account_numbers():
    shown = everything_shown_to("BCB")
    assert WORDS in shown
    assert VICTIM in shown
    assert MULE not in shown
    assert SECOND_MULE not in shown


def test_a_bank_that_holds_the_money_never_reads_the_victims_words_or_account():
    shown = everything_shown_to("NEON")
    assert SECOND_MULE in shown
    assert WORDS not in shown
    assert VICTIM not in shown
    assert MULE not in shown
    assert "Asked DOEL" not in shown
    assert "TX-9" not in shown


def test_the_operator_sees_every_step_but_not_the_customers_words():
    shown = everything_shown_to(None)
    assert WORDS not in shown
    assert "Asked DOEL" in shown


def test_the_money_map_shows_a_bank_only_the_payments_that_touched_it():
    person = viewer("DOEL")
    drawing = eyes_of(person, CASE, Place.MONEY_BANK).money_map(CASE, [FREEZE])
    assert [line["ref"] for line in drawing["payments"]] == ["TX-1", "TX-2"]
    assert next(node for node in drawing["accounts"] if node["bank"] == "NEON")["frozen"] is None
    everyone_else = eyes_of(viewer("NEON"), CASE, Place.MONEY_BANK).money_map(CASE, [FREEZE])
    assert [line["ref"] for line in everyone_else["payments"]] == ["TX-2"]


def test_a_bank_reads_in_one_sentence_what_reached_it_and_what_is_left():
    neon = eyes_of(viewer("NEON"), CASE, Place.MONEY_BANK)
    assert neon.summary(CASE, [FREEZE]) == "30,000 Tk of stolen money reached your bank. 30,000 Tk is frozen."
    doel = eyes_of(viewer("DOEL"), CASE, Place.MONEY_BANK)
    assert doel.summary(CASE, [FREEZE]) == "30,000 Tk of stolen money reached your bank and moved on again."


def test_a_question_about_an_account_at_another_bank_shows_each_bank_only_its_own_side():
    case = Case(
        kind=CaseKind.ACCESS, bank="BCB", facts={"accounts": [MULE]}, summary="They ask about a wife's account."
    )
    steps = [
        step(StepKind.MESSAGE, "Opened a case", WORDS, private=True),
        step(StepKind.CHECK, f"Checked {MULE} for signs of theft", "TX-5 (4,000 Tk at 22:10)", ["TX-5"], "DOEL"),
        step(StepKind.DECISION, "Decided to share nothing about the account", "No code."),
    ]

    def shown_to(bank):
        place = place_of(viewer(bank), case, [])
        return place, json.dumps([eyes_of(viewer(bank), case, place).step(one) for one in steps], default=str)

    place, callers_bank = shown_to("BCB")
    assert (place, WORDS in callers_bank) == (Place.CUSTOMERS_BANK, True)
    assert "4,000" not in callers_bank and "TX-5" not in callers_bank
    place, accounts_bank = shown_to("DOEL")
    assert (place, WORDS in accounts_bank) == (Place.ASKED_BANK, False)
    assert "4,000" in accounts_bank and "share nothing" in accounts_bank
    assert place_of(viewer("NEON"), case, []) is None
    assert why_visible(Place.CUSTOMERS_BANK, case) != why_visible(Place.CUSTOMERS_BANK, CASE)
