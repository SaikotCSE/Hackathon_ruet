"""What we ask each bank for. The rules come from the real documents, the people are invented."""

from datetime import timedelta

import pytest

from app.engine.money import Proof, plan_account, plan_release
from app.engine.tables import Action, ActionStatus, Freeze
from app.engine.trace import follow
from app.rules.book import base_rules
from app.rules.model import Evidence, Requirement
from tests.people import START, VICTIM, account, minute, paid

STORY = Proof(statement=("ST-1",))
WITH_REPORT = Proof(statement=("ST-1",), police_report=("F-1",))
WANTS_REPORT = {"status": "REJECTED", "reason": "POLICE_REPORT_REQUIRED"}
WANTS_MORE = {"status": "REJECTED", "reason": "EVIDENCE_MISSING"}


def plan(holder, amount, *, proof=STORY, actions=(), freezes=(), at=5.0, balance=900_000, spent=(), book=None):
    theft = paid("TX-1", VICTIM, holder, amount, 0)
    everyday = [paid(f"TX-5{n}", holder, "DW-0777", small, n + 1) for n, small in enumerate(spent)]
    holding = follow([theft], {holder: everyday}).holdings[holder]
    record = account(holder, balance=balance)
    rules = (book or base_rules()).for_bank(record.bank, START.date())
    return plan_account(holding, record, rules, proof, list(actions), list(freezes), minute(at))


def sent(request, result=None, purpose="freeze #1", at=5.0):
    status = ActionStatus.DONE if result else ActionStatus.STARTED
    return Action(
        type=request["type"], request=request, result=result, purpose=purpose, status=status, finished_at=minute(at)
    )


def frozen(holder, amount, basis, kind="PERMANENT", status="ACTIVE", at=10.0):
    return Freeze(
        freeze_id="FZ-1", account_id=holder, bank=account(holder).bank, amount=amount, basis=basis, kind=kind,
        status=status, placed_at=minute(at), ends_at=minute(at + 30) if kind == "TEMPORARY" else None,
    )  # fmt: skip


@pytest.mark.parametrize(
    ("holder", "amount", "proof", "basis", "evidence"),
    [
        ("BC-0009", 60_000, Proof(), "BC-M04", ["TX-1"]),
        ("DW-0009", 40_000, Proof(), "DW-C11", ["TX-1"]),
        ("NB-0009", 25_000, Proof(), "NB-M03", ["TX-1"]),
        ("NB-0009", 25_001, STORY, "NB-C14", ["TX-1", "ST-1"]),
        ("SK-0009", 10_000, STORY, "SK-M01", ["TX-1", "ST-1"]),
    ],
)
def test_each_bank_gets_its_own_document_and_proof(holder, amount, proof, basis, evidence):
    request = plan(holder, amount, proof=proof).actions[0].request
    assert (request["basis"], request["evidence"], request["amount"]) == (basis, evidence, amount)


def test_large_sums_at_byte_city_bank_need_an_approval_first():
    first = plan("BC-0009", 150_000).actions[0].request
    assert first["type"] == "ESCALATE"
    approved = sent(first, {"status": "APPROVED", "evidence_id": "AP-1"}, "escalate")
    request = plan("BC-0009", 150_000, actions=[approved]).actions[0].request
    assert (request["type"], "AP-1" in request["evidence"]) == ("REQUEST_FREEZE", True)
    refused = sent(first, {"status": "REFUSED", "reason": "x"}, "escalate")
    after_refusal = plan("BC-0009", 150_000, actions=[refused])
    assert (after_refusal.actions, len(after_refusal.blocked)) == ([], 1)


def test_a_limit_per_request_splits_the_amount():
    first = plan("DW-0009", 80_000).actions[0].request
    assert first["amount"] == 50_000
    second = plan("DW-0009", 80_000, actions=[sent(first)]).actions[0].request
    assert second["amount"] == 30_000


def test_old_harbour_wants_the_night_channel_only_at_night():
    assert "channel" not in plan("OH-0009", 9_000, at=10).actions[0].request
    late = plan("OH-0009", 9_000, at=95).actions[0].request
    assert (late["channel"], late["basis"]) == ("NIGHT", "OH-M05")


def test_missing_proof_is_reported_instead_of_sending_a_request_that_must_fail():
    result = plan("NB-0009", 60_000, proof=Proof())
    assert (result.actions, Evidence.STATEMENT in result.missing) == ([], True)


def test_we_never_ask_for_more_than_is_still_there():
    assert plan("DW-0009", 40_000, balance=12_000).actions[0].request["amount"] == 12_000
    assert plan("DW-0009", 40_000, balance=300).actions == []


def test_a_bank_that_misses_proof_gets_all_we_have_once_and_never_the_same_request_twice():
    refusal = {"status": "REJECTED", "reason": "EVIDENCE_MISSING"}
    first = plan("SK-0009", 10_000).actions[0].request
    second = plan("SK-0009", 10_000, actions=[sent(first, refusal)]).actions[0].request
    assert (first["evidence"], second["evidence"]) == (["TX-1", "ST-1"], ["TX-1", "SK-0009", "ST-1"])
    result = plan("SK-0009", 10_000, actions=[sent(first, refusal), sent(second, refusal)])
    assert (result.actions, len(result.blocked)) == ([], 1)


def test_a_report_that_a_bank_asks_for_is_sent_when_it_arrives():
    """Also when we read its rule differently, as with a document that changed during the run."""
    first = plan("DW-0009", 40_000).actions[0].request
    refused = sent(first, {"status": "REJECTED", "reason": "POLICE_REPORT_REQUIRED"})
    assert Evidence.POLICE_REPORT in plan("DW-0009", 40_000, actions=[refused]).missing
    with_report = Proof(statement=("ST-1",), police_report=("F-1",))
    second = plan("DW-0009", 40_000, actions=[refused], proof=with_report).actions[0].request
    assert "F-1" in second["evidence"]


def test_nothing_else_is_sent_while_a_bank_waits_for_the_report():
    """More proof of another kind would only cost a second refusal, and some minutes."""
    first = plan("DW-0009", 20_000, proof=Proof()).actions[0].request
    refused = sent(first, WANTS_REPORT)
    waiting = plan("DW-0009", 20_000, proof=STORY, actions=[refused])
    assert (waiting.actions, waiting.blocked) == ([], [])
    assert waiting.missing == {Evidence.POLICE_REPORT}
    [second] = plan("DW-0009", 20_000, proof=WITH_REPORT, actions=[refused]).actions
    assert "F-1" in second.request["evidence"]


def test_while_the_report_is_on_its_way_another_rule_of_the_bank_can_hold_the_money():
    first = plan("NB-0009", 20_000).actions[0].request
    assert first["basis"] == "NB-M03"
    meanwhile = plan("NB-0009", 20_000, actions=[sent(first, WANTS_REPORT)])
    assert [action.request["basis"] for action in meanwhile.actions] == ["NB-C14"]
    assert Evidence.POLICE_REPORT in meanwhile.missing


def test_a_bank_that_hides_balances_is_asked_for_less_when_there_is_too_little():
    refusal, actions, amounts = {"status": "REJECTED", "reason": "INSUFFICIENT_BALANCE"}, [], []
    for _ in range(3):
        hidden = plan("SK-0009", 35_000, balance=None, spent=(400, 300), actions=actions)
        amounts.append(hidden.actions[0].request["amount"])
        actions.append(sent(hidden.actions[0].request, refusal))
    assert amounts == [35_000, 34_300, 17_150]


def test_a_temporary_freeze_is_renewed_early_and_confirmed_when_the_report_comes():
    freeze = frozen("NB-0009", 60_000, "NB-C14", "TEMPORARY")
    early = plan("NB-0009", 60_000, freezes=[freeze], at=15)
    assert (early.actions, early.renew_at) == ([], freeze.placed_at + timedelta(minutes=10))
    renewal = plan("NB-0009", 60_000, freezes=[freeze], at=21).actions[0]
    assert (renewal.request["type"], renewal.purpose.startswith("renew")) == ("REQUEST_FREEZE", True)
    with_report = Proof(statement=("ST-1",), police_report=("F-1",))
    confirm = plan("NB-0009", 60_000, freezes=[freeze], proof=with_report, at=15).actions[0].request
    assert (confirm["type"], confirm["evidence"]) == ("CONFIRM_FREEZE", ["TX-1", "F-1"])


def test_a_bank_that_misses_proof_for_a_confirmation_gets_all_we_have_once():
    freeze = frozen("NB-0009", 20_000, "NB-C14", "TEMPORARY")
    first = plan("NB-0009", 20_000, freezes=[freeze], at=12).actions[0].request
    refused = sent(first, WANTS_MORE, "confirm FZ-1 #1")
    [again] = plan("NB-0009", 20_000, freezes=[freeze], at=16, actions=[refused]).actions
    assert (first["evidence"], again.request["evidence"]) == (["TX-1"], ["TX-1", "NB-0009", "ST-1"])
    assert again.purpose != refused.purpose
    both = [refused, sent(again.request, WANTS_MORE, again.purpose)]
    assert plan("NB-0009", 20_000, freezes=[freeze], at=19, actions=both).actions == []


def test_a_report_that_a_bank_wants_for_a_confirmation_is_asked_for_and_then_sent():
    """Up to 25,000 Tk the circular wants none, but the bank has the last word."""
    freeze = frozen("NB-0009", 20_000, "NB-C14", "TEMPORARY")
    first = plan("NB-0009", 20_000, freezes=[freeze], at=12).actions[0].request
    refused = sent(first, WANTS_REPORT, "confirm FZ-1 #1")
    waiting = plan("NB-0009", 20_000, freezes=[freeze], at=16, actions=[refused])
    assert (waiting.actions, waiting.missing) == ([], {Evidence.POLICE_REPORT})
    [renewal] = plan("NB-0009", 20_000, freezes=[freeze], at=21, actions=[refused]).actions
    assert renewal.purpose.startswith("renew")
    [again] = plan("NB-0009", 20_000, freezes=[freeze], at=21, actions=[refused], proof=WITH_REPORT).actions
    assert (again.request["type"], "F-1" in again.request["evidence"]) == ("CONFIRM_FREEZE", True)


def test_a_temporary_freeze_that_needs_no_statement_is_renewed_without_one():
    old = next(doc for doc in base_rules().documents if doc.id == "NB-C14")
    only_a_trace = old.freeze.model_copy(update={"needs": [Requirement(evidence=Evidence.TRACE)]})
    new = old.model_copy(update={"id": "XX-C1", "replaces": "NB-C14", "freeze": only_a_trace})
    book = base_rules().with_change("NB-C14", new)
    freeze = frozen("NB-0009", 60_000, "XX-C1", "TEMPORARY")
    [renewal] = plan("NB-0009", 60_000, freezes=[freeze], at=21, proof=Proof(), book=book).actions
    assert (renewal.purpose.startswith("renew"), renewal.request["evidence"]) == (True, ["TX-1"])


def test_a_permanent_freeze_is_never_renewed_when_a_new_rule_lets_freezes_end():
    """It has no end of its own. It waits for the proof that confirms it under the new rule."""
    old = next(doc for doc in base_rules().documents if doc.id == "DW-C11")
    trace, report = (Requirement(evidence=kind) for kind in (Evidence.TRACE, Evidence.POLICE_REPORT))
    for_a_while = {"lasts_minutes": 30, "renewable": True, "needs": [trace], "confirm_needs": [trace, report]}
    new = {"id": "XX-C1", "replaces": "DW-C11", "freeze": old.freeze.model_copy(update=for_a_while)}
    book = base_rules().with_change("DW-C11", old.model_copy(update=new))
    freeze = frozen("DW-0009", 40_000, "DW-C11", status="UNDER_REVIEW")
    waiting = plan("DW-0009", 40_000, freezes=[freeze], at=40, book=book)
    assert (waiting.actions, waiting.missing) == ([], {Evidence.POLICE_REPORT})
    [confirm] = plan("DW-0009", 40_000, freezes=[freeze], at=45, proof=WITH_REPORT, book=book).actions
    assert (confirm.request["type"], confirm.request["evidence"]) == ("CONFIRM_FREEZE", ["TX-1", "F-1"])


def test_a_freeze_whose_circular_was_replaced_is_renewed_under_the_new_one():
    old = next(doc for doc in base_rules().documents if doc.id == "NB-C14")
    book = base_rules().with_change("NB-C14", old.model_copy(update={"id": "XX-C1", "replaces": "NB-C14"}))
    freeze = frozen("NB-0009", 60_000, "NB-C14", "TEMPORARY")
    [renewal] = plan("NB-0009", 60_000, freezes=[freeze], at=21, book=book).actions
    assert renewal.purpose.startswith("renew")
    assert (renewal.request["basis"], renewal.documents) == ("XX-C1", ("XX-C1",))


def test_a_confirmation_waits_for_a_renewal_that_is_on_its_way():
    freeze = frozen("NB-0009", 60_000, "NB-C14", "TEMPORARY")
    renewal = plan("NB-0009", 60_000, freezes=[freeze], at=21).actions[0]
    everything = {"freezes": [freeze], "proof": Proof(statement=("ST-1",), police_report=("F-1",))}
    on_its_way = sent(renewal.request, purpose=renewal.purpose)
    assert plan("NB-0009", 60_000, actions=[on_its_way], at=22, **everything).actions == []
    answered = sent(renewal.request, {"status": "ACCEPTED", "freeze_id": "FZ-1"}, renewal.purpose)
    confirm = plan("NB-0009", 60_000, actions=[answered], at=28, **everything).actions[0]
    assert confirm.request["type"] == "CONFIRM_FREEZE"


def test_a_freeze_under_review_is_confirmed_under_the_new_document():
    freeze = frozen("DW-0009", 30_000, "DW-C11", status="UNDER_REVIEW")
    theft = paid("TX-1", VICTIM, "DW-0009", 30_000, 0)
    old = base_rules().for_bank("DOEL", START.date()).documents
    replaced = next(doc for doc in old if doc.id == "DW-C11")
    changed = base_rules().with_change("DW-C11", replaced.model_copy(update={"id": "DW-X1", "replaces": "DW-C11"}))
    holding = follow([theft], {"DW-0009": []}).holdings["DW-0009"]
    rules = changed.for_bank("DOEL", START.date())
    result = plan_account(holding, account("DW-0009"), rules, STORY, [], [freeze], minute(20))
    assert (result.actions[0].request["type"], result.actions[0].request["basis"]) == ("CONFIRM_FREEZE", "DW-X1")


def test_when_a_new_rule_wants_an_approval_we_get_it_before_we_confirm():
    freeze = frozen("BC-0009", 85_000, "BC-M04", status="UNDER_REVIEW")
    old = next(doc for doc in base_rules().documents if doc.id == "BC-M04")
    needs = [Requirement(evidence=Evidence.TRACE), Requirement(evidence=Evidence.APPROVAL, above=60_000)]
    stricter = old.model_copy(
        update={"id": "BC-X1", "replaces": "BC-M04", "freeze": old.freeze.model_copy(update={"needs": needs})}
    )
    rules = base_rules().with_change("BC-M04", stricter).for_bank("BCB", START.date())
    theft = paid("TX-1", VICTIM, "BC-0009", 85_000, 0)
    holding = follow([theft], {"BC-0009": []}).holdings["BC-0009"]
    first = plan_account(holding, account("BC-0009"), rules, STORY, [], [freeze], minute(20)).actions[0].request
    assert (first["type"], first["amount"]) == ("ESCALATE", 85_000)
    approved = sent(first, {"status": "APPROVED", "evidence_id": "AP-1"}, "escalate")
    then = plan_account(holding, account("BC-0009"), rules, STORY, [approved], [freeze], minute(30)).actions[0].request
    assert (then["type"], then["basis"], then["evidence"]) == ("CONFIRM_FREEZE", "BC-X1", ["TX-1", "AP-1"])


def test_renewals_do_not_use_up_the_limit_on_requests():
    request = {"type": "REQUEST_FREEZE", "account_id": "NB-0009", "amount": 60_000, "basis": "NB-C14", "evidence": []}
    accepted = {"status": "ACCEPTED", "freeze_id": "FZ-1", "kind": "TEMPORARY"}
    renewals = [sent(request, accepted, f"renew {i}", at=10 + i) for i in range(8)]
    lapsed = frozen("NB-0009", 60_000, "NB-C14", "TEMPORARY", "LAPSED")
    assert plan("NB-0009", 60_000, actions=renewals, freezes=[lapsed], at=50).actions


def test_times_are_city_times():
    assert minute(95) - START == timedelta(minutes=95)
    assert f"{minute(95):%H:%M}" == "23:35"


def test_money_that_we_gave_back_is_never_frozen_again():
    given_back = frozen("DW-0009", 30_000, "DW-C11", status="RELEASED")
    assert plan("DW-0009", 30_000, freezes=[given_back]).actions == []


@pytest.mark.parametrize(
    ("bank", "evidence"),
    [
        ("BCB", ["ACC", "TX-1"]),
        ("DOEL", ["ACC", "ST-1"]),
        ("NEON", ["ACC", "ST-1"]),
        ("OHB", ["ACC", "TX-1"]),
        ("SKY", ["ACC", "ST-1"]),
    ],
)
def test_a_release_sends_what_that_bank_asks_for_and_then_everything_once_more(bank, evidence):
    rules = base_rules().for_bank(bank, START.date())
    proof = {Evidence.ACCOUNT_CHECK: ("ACC",), Evidence.TRACE: ("TX-1",), Evidence.STATEMENT: ("ST-1",)}
    first = plan_release("FZ-1", "ACC", 9_000, rules, proof, [], "why")
    assert first.request["evidence"] == evidence
    second = plan_release("FZ-1", "ACC", 9_000, rules, proof, [sent(first.request)], "why")
    assert second.request["evidence"] == ["ACC", "TX-1", "ST-1"]
    assert plan_release("FZ-1", "ACC", 9_000, rules, proof, [sent(first.request)] * 2, "why") is None
