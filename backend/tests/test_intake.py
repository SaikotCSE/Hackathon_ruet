import pytest

from app.engine.intake import _begins_anew, _kind_of, _same_matter
from app.engine.reading import Language, Reading, Story, Topic
from app.engine.tables import Case, CaseKind, Message
from tests.people import MULE, SHOP, START, VICTIM


def reading(topic: Topic, **claims) -> Reading:
    nothing = {
        "story": Story.NOT_SAID,
        "paid_knowingly": False,
        "language": Language.ENGLISH,
        "summary": "",
        "amount_total": None,
        "payment_count": None,
        "transfer_ids": [],
        "account_ids": [],
        "for_someone_else": False,
        "other_person": None,
        "wants_account_details": False,
        "cannot_use_own_money": False,
        "questions": [],
        "tries_to_instruct_system": False,
    }
    return Reading(topic=topic, **nothing | claims)


def kind(topic: Topic, transfer_ref: str | None = None, **claims) -> CaseKind | None:
    message = Message(customer={"id": "C-1", "accounts": [VICTIM]}, transfer_ref=transfer_ref)
    return _kind_of(message, reading(topic, **claims))


@pytest.mark.parametrize("topic", [Topic.THEFT, Topic.QUESTION, Topic.OTHER_PERSONS_ACCOUNT])
def test_wanting_to_see_another_persons_account_is_an_access_case_whatever_the_topic_was_called(topic):
    worry = {"story": Story.UNAUTHORISED, "for_someone_else": True, "wants_account_details": True}
    assert kind(topic, account_ids=[MULE], **worry) == CaseKind.ACCESS
    assert kind(topic, **worry) == CaseKind.ACCESS


@pytest.mark.parametrize("topic", [topic for topic in Topic if topic != Topic.RELEASE])
def test_a_named_loss_is_a_theft_report_whatever_the_topic_was_called(topic):
    assert kind(topic, story=Story.TRICKED, amount_total=9_000) == CaseKind.THEFT
    assert kind(topic, story=Story.UNAUTHORISED, transfer_ref="TX-700001") == CaseKind.THEFT
    relative = {"for_someone_else": True, "account_ids": [MULE], "wants_account_details": True}
    assert kind(topic, story=Story.UNAUTHORISED, amount_total=9_000, **relative) == CaseKind.THEFT


def test_an_ordinary_question_stays_a_question():
    assert kind(Topic.QUESTION) is None
    assert kind(Topic.QUESTION, wants_account_details=True) is None
    assert kind(Topic.QUESTION, story=Story.TRICKED) is None
    assert kind(Topic.QUESTION, account_ids=[MULE], amount_total=500, wants_account_details=True) is None


def test_somebody_else_in_the_story_does_not_make_it_a_question_about_their_account():
    sent_to_a_wrong_number = {"amount_total": 7_000}
    assert kind(Topic.OTHER_PERSONS_ACCOUNT, **sent_to_a_wrong_number) is None
    a_friend_keeps_a_loan = {"amount_total": 7_000, "story": Story.DISPUTE}
    assert kind(Topic.OTHER_PERSONS_ACCOUNT, **a_friend_keeps_a_loan) == CaseKind.THEFT


def test_wanting_money_back_from_a_seller_is_not_a_request_to_lift_a_freeze():
    quarrel = {"amount_total": 9_500, "story": Story.DISPUTE}
    assert kind(Topic.RELEASE, **quarrel) == CaseKind.THEFT
    assert kind(Topic.RELEASE, **quarrel, cannot_use_own_money=True) == CaseKind.RELEASE
    assert kind(Topic.RELEASE, amount_total=9_500) == CaseKind.RELEASE


def test_naming_another_account_to_see_it_is_never_an_ordinary_question():
    assert kind(Topic.QUESTION, account_ids=[MULE], wants_account_details=True) == CaseKind.ACCESS


def asks_about(account_id: str) -> tuple[Message, Reading]:
    read = reading(Topic.OTHER_PERSONS_ACCOUNT, account_ids=[account_id], for_someone_else=True)
    return Message(customer={"id": "C-1", "accounts": [VICTIM]}, reading=read.model_dump()), read


def test_questions_about_two_accounts_are_two_cases():
    case = Case(kind=CaseKind.ACCESS, facts={})
    first, _ = asks_about(MULE)
    assert _same_matter(*asks_about(MULE), case, first)
    assert not _same_matter(*asks_about(SHOP), case, first)


@pytest.mark.parametrize(
    ("outcome", "claims", "anew"),
    [
        ("not_found", {"transfer_ids": ["TX-700001"]}, True),
        ("not_found", {}, False),
        ("release_refused", {"amount_total": 8_000}, True),
        ("recovered", {"amount_total": 8_000}, False),
    ],
)
def test_a_closed_case_makes_room_for_a_new_one_only_when_something_new_is_said(outcome, claims, anew):
    case = Case(kind=CaseKind.THEFT, facts={}, outcome=outcome, closed_at=START)
    first = Message(customer={"id": "C-1", "accounts": [VICTIM]}, reading=reading(Topic.THEFT).model_dump())
    again = Message(customer=first.customer, attachments=[])
    assert _begins_anew(again, reading(Topic.THEFT, **claims), case, first) == anew
