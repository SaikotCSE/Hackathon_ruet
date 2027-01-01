from types import SimpleNamespace

from app.engine.closing import Outcome
from app.engine.report import outcome_name, write_report
from app.engine.tables import Freeze
from app.engine.trace import follow
from tests.people import MULE, SECOND_MULE, VICTIM, minute, paid


def case_file(**facts) -> SimpleNamespace:
    owner = {"summary": "The customer reports a stolen payment.", "for_someone_else": False}
    relative = {"summary": "The customer reports a theft from a relative.", "for_someone_else": True}
    return SimpleNamespace(
        messages=[
            SimpleNamespace(at=minute(0), reading=owner),
            SimpleNamespace(at=minute(5), reading=relative),
        ],
        case=SimpleNamespace(facts=facts, unsure="Nobody has confirmed the amount."),
        freezes=[
            Freeze(
                freeze_id="FZ-1", account_id=SECOND_MULE, bank="NEON", amount=30_000, basis="NB-C14",
                kind="TEMPORARY", status="LAPSED",
            )
        ],
        actions=[
            SimpleNamespace(type="REQUEST_FREEZE", bank="NEON", result={"status": "REJECTED", "reason": "NO_BALANCE"})
        ],
    )  # fmt: skip


def test_a_report_has_one_line_for_each_thing_an_officer_needs():
    stolen = paid("TX-1", VICTIM, MULE, 40_000, 0)
    moved_on = paid("TX-2", MULE, SECOND_MULE, 30_000, 3)
    trace = follow([stolen], {MULE: [stolen, moved_on], SECOND_MULE: [moved_on]})
    conditions = [
        {"reason": "TX-1: 40,000 Tk left the caller's own account.", "holds": True, "evidence": ["TX-1"]},
        {"reason": "The caller had never paid this account before.", "holds": True, "evidence": []},
    ]
    verdicts = {"TX-1": {"verdict": "theft", "conditions": conditions}}
    lines = dict(
        line.split(": ", 1) for line in write_report(case_file(verdicts=verdicts), "partial", trace, []).split("\n")
    )
    assert lines["Outcome"] == "Partly recovered."
    assert lines["Claim at 22:05 by someone else"] == "The customer reports a theft from a relative."
    assert "We judged it as theft. The caller had never paid this account before." in lines["Decision"]
    assert f"30,000 Tk went from {MULE} to {SECOND_MULE}" in lines["Trail"]
    assert f"10,000 Tk is still in {MULE}." in lines["Trail"]
    assert lines["Freeze"] == (
        f"30,000 Tk in {SECOND_MULE} under NB-C14 (FZ-1, temporary, ended before it was confirmed)."
    )
    assert lines["Refused"] == "NEON refused our freeze request (no balance)."
    assert lines["Not sure"] == "Nobody has confirmed the amount."
    assert lines["Next"].startswith("Decide on returning the frozen part")


def test_every_outcome_has_a_name_that_an_officer_understands():
    assert len({outcome_name(outcome) for outcome in Outcome}) == len(Outcome)
