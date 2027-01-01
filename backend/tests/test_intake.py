import pytest

from app.engine.intake import _kind_of
from app.engine.reading import Language, Reading, Story, Topic
from app.engine.tables import CaseKind, Message
from tests.people import MULE, VICTIM


def kind(topic: Topic, transfer_ref: str | None = None, **claims) -> CaseKind | None:
    reading = Reading(
        topic=topic,
        **{
            "story": Story.NOT_SAID,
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
        | claims,
    )
    return _kind_of(Message(customer={"id": "C-1", "accounts": [VICTIM]}, transfer_ref=transfer_ref), reading)


@pytest.mark.parametrize("topic", [Topic.THEFT, Topic.QUESTION, Topic.OTHER_PERSONS_ACCOUNT])
def test_wanting_to_see_another_persons_account_is_an_access_case_whatever_the_topic_was_called(topic):
    worry = {"story": Story.UNAUTHORISED, "for_someone_else": True, "wants_account_details": True}
    assert kind(topic, account_ids=[MULE], **worry) == CaseKind.ACCESS
    assert kind(topic, **worry) == CaseKind.ACCESS


@pytest.mark.parametrize("topic", [Topic.THEFT, Topic.QUESTION, Topic.NOTHING_TO_DO])
def test_a_named_loss_is_a_theft_report_whatever_the_topic_was_called(topic):
    assert kind(topic, story=Story.TRICKED, amount_total=9_000) == CaseKind.THEFT
    assert kind(topic, story=Story.UNAUTHORISED, transfer_ref="TX-700001") == CaseKind.THEFT
    relative = {"for_someone_else": True, "account_ids": [MULE], "wants_account_details": True}
    assert kind(topic, story=Story.UNAUTHORISED, amount_total=9_000, **relative) == CaseKind.THEFT


def test_an_ordinary_question_stays_a_question():
    assert kind(Topic.QUESTION) is None
    assert kind(Topic.QUESTION, wants_account_details=True) is None
    assert kind(Topic.QUESTION, story=Story.TRICKED) is None
