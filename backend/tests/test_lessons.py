from app.engine.lessons import is_similar, theft_features
from app.engine.reading import Story
from app.engine.signs import Nature
from tests.people import MULE, SECOND_MULE, VICTIM, checked, paid

KNOWN = [paid("TX-0", VICTIM, MULE, 900, -60 * 24 * 40)]


def features(account_id=MULE, nature=Nature.SUSPICIOUS, dealings=(), story=Story.TRICKED, signs=("a", "b")):
    return theft_features(checked(account_id, nature), list(dealings), story) | {"signs": list(signs)}


def test_the_same_situation_with_other_people_is_similar():
    assert is_similar(features(MULE), features(SECOND_MULE))


def test_another_story_or_an_earlier_relationship_makes_it_a_different_situation():
    assert not is_similar(features(), features(story=Story.DISPUTE))
    assert not is_similar(features(), features(dealings=KNOWN))
    assert not is_similar(features(), features(nature=Nature.UNCLEAR))


def test_both_names_for_a_theft_story_are_the_same_situation():
    assert is_similar(features(story=Story.TRICKED), features(story=Story.UNAUTHORISED))
    assert not is_similar(features(story=Story.UNAUTHORISED), features(story=Story.NOT_SAID))


def test_at_least_half_of_the_signs_must_agree():
    assert is_similar(features(signs=("a", "b")), features(signs=("a",)))
    assert not is_similar(features(signs=("a", "b", "c")), features(signs=("a",)))


def test_a_lesson_never_contains_an_account_or_an_amount():
    assert MULE not in str(features()) and "TX-" not in str(features(dealings=KNOWN))
