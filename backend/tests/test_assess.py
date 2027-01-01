import pytest

from app.engine.assess import AGAINST_A_CORRECTION, Opinion, Verdict, against_a_correction, assess
from app.engine.reading import Story
from app.engine.signs import Nature
from tests.people import MULE, VICTIM, checked, paid

PAYMENT = paid("TX-1", VICTIM, MULE, 25_000, 0)
EARLIER = [paid("TX-0", VICTIM, MULE, 900, -60 * 24 * 40, "rent share")]


def judge(nature=Nature.SUSPICIOUS, story=Story.TRICKED, dealings=(), heard=True, opinion=None, corrected=False):
    return assess(
        PAYMENT,
        from_own_account=True,
        story=story,
        receiver=checked(MULE, nature),
        dealings=list(dealings),
        heard_story=heard,
        opinion=opinion,
        corrected=corrected,
    )


def test_theft_is_decided_at_once_when_every_condition_holds():
    result = judge(heard=False)
    assert result.verdict == Verdict.THEFT
    assert all(condition.holds for condition in result.conditions)
    assert all(
        condition.evidence for condition in result.conditions if condition.name.startswith(("The bank", "Nothing"))
    )


def test_people_are_heard_before_their_report_is_refused():
    assert judge(Nature.UNCLEAR, dealings=EARLIER, heard=False).verdict == Verdict.OPEN
    assert judge(Nature.UNCLEAR, dealings=EARLIER).verdict == Verdict.NOT_THEFT


def test_no_opinion_can_freeze_an_account_that_the_caller_knew_and_that_looks_normal():
    assert judge(Nature.UNCLEAR, dealings=EARLIER, opinion=Opinion.THEFT).verdict == Verdict.NOT_THEFT


def test_a_known_receiver_that_looks_bad_needs_a_second_opinion():
    assert judge(dealings=EARLIER).verdict == Verdict.OPEN
    assert judge(dealings=EARLIER, opinion=Opinion.THEFT).verdict == Verdict.THEFT
    assert judge(dealings=EARLIER, opinion=Opinion.CANNOT_TELL).verdict == Verdict.NOT_THEFT


@pytest.mark.parametrize("opinion", [Opinion.NOT_THEFT, Opinion.CANNOT_TELL])
def test_a_quarrel_about_goods_is_not_theft(opinion):
    assert judge(story=Story.DISPUTE, opinion=opinion).verdict == Verdict.NOT_THEFT


def test_an_honest_business_keeps_its_income():
    assert judge(Nature.ORDINARY, opinion=Opinion.THEFT).verdict == Verdict.HONEST_RECEIVER


def test_without_a_warning_sign_we_ask_and_then_say_that_we_are_unsure():
    assert judge(Nature.UNCLEAR, heard=False).verdict == Verdict.OPEN
    result = judge(Nature.UNCLEAR, opinion=Opinion.THEFT)
    assert (result.verdict, bool(result.unsure)) == (Verdict.THEFT, True)


def test_an_officers_correction_can_stop_a_freeze_but_not_start_one():
    assert judge(opinion=Opinion.NOT_THEFT).verdict == Verdict.THEFT
    assert judge(opinion=Opinion.NOT_THEFT, corrected=True).verdict == Verdict.NOT_THEFT
    known_shop = judge(Nature.UNCLEAR, dealings=EARLIER, opinion=Opinion.THEFT, corrected=True)
    assert known_shop.verdict == Verdict.NOT_THEFT


def test_deciding_against_an_officers_correction_is_never_done_quietly():
    sure = judge(opinion=Opinion.CANNOT_TELL, corrected=True)
    assert (sure.verdict, sure.unsure) == (Verdict.THEFT, None)
    assert against_a_correction(sure).unsure == AGAINST_A_CORRECTION
    doubtful = judge(Nature.UNCLEAR, opinion=Opinion.THEFT)
    assert against_a_correction(doubtful).unsure == f"{doubtful.unsure} {AGAINST_A_CORRECTION}"
