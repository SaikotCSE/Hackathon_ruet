"""A bank replaces a document in the middle of a run. The new documents here are invented."""

from datetime import time

import pytest

from app.engine.rule_changes import ChangedRule, rule_after
from app.rules.book import base_rules
from app.rules.model import Evidence

NOTHING = {
    "statement": "same",
    "account_check": "same",
    "police_report_above": "same",
    "approval_above": "same",
    "most_in_one_request": "same",
    "one_request_per_account": "same",
    "lasts_minutes": "same",
    "confirming_needs_police_report_above": "same",
    "night_channel": "same",
    "summary": "Something changed.",
}


def after(withdrawn: str, **changes):
    old = next(doc for doc in base_rules().documents if doc.id == withdrawn)
    document = {"id": "XX-C1", "issuer": old.issuer, "title": "New", "effective": "2027-01-01"}
    return old, rule_after(document, old, ChangedRule(**NOTHING | changes))


@pytest.mark.parametrize("withdrawn", ["BC-M04", "DW-C11", "NB-M03", "NB-C14", "OH-M05", "OH-C07", "SK-M01"])
def test_what_a_new_document_does_not_mention_stays_as_it_was(withdrawn):
    old, new = after(withdrawn)
    assert (new.id, new.replaces) == ("XX-C1", withdrawn)
    assert (new.freeze, new.night_desk, new.release_needs) == (old.freeze, old.night_desk, old.release_needs)


def test_only_the_named_condition_changes():
    _, new = after("BC-M04", approval_above="60,000 Tk")
    assert new.freeze.proof_for(60_000) == {Evidence.TRACE}
    assert new.freeze.proof_for(60_001) == {Evidence.TRACE, Evidence.APPROVAL}
    assert new.freeze.one_request_per_account and new.freeze.max_per_request is None


def test_always_never_and_yes_are_understood():
    _, new = after("NB-M03", police_report_above="always", statement="yes")
    assert new.freeze.proof_for(1) == {Evidence.TRACE, Evidence.POLICE_REPORT, Evidence.STATEMENT}
    _, new = after("NB-M03", police_report_above="never")
    assert new.freeze.proof_for(900_000) == {Evidence.TRACE}


def test_a_temporary_freeze_can_last_longer_or_become_permanent():
    _, longer = after("NB-C14", lasts_minutes="45", statement="no")
    assert (longer.freeze.lasts_minutes, longer.freeze.renewable) == (45, True)
    assert longer.freeze.proof_to_confirm(30_000) == {Evidence.TRACE, Evidence.POLICE_REPORT}
    _, permanent = after("NB-C14", lasts_minutes="permanent")
    assert not permanent.freeze.is_temporary and permanent.freeze.confirm_needs == []


def test_new_hours_for_the_night_desk_do_not_become_a_rule_about_freezing():
    _, new = after("OH-C07", night_channel="22:00-7:00", statement="yes")
    assert (new.night_desk.starts, new.night_desk.ends) == (time(22), time(7))
    assert new.freeze is None


def test_a_document_that_nobody_could_read_keeps_the_old_conditions_under_its_own_name():
    old = next(doc for doc in base_rules().documents if doc.id == "DW-C11")
    document = {"id": "XX-C1", "issuer": "DOEL", "title": "New", "effective": "2027-01-01"}
    new = rule_after(document, old, None)
    assert (new.id, new.freeze) == ("XX-C1", old.freeze)
