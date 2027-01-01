import pytest

from app.engine.reading import (
    ACCOUNT_ID,
    TRANSFER_ID,
    AnswerReading,
    Language,
    Story,
    Topic,
    _by_script,
    _settled_story,
    amounts_in,
    find_ids,
    largest_amount,
    read_without_model,
)


@pytest.mark.parametrize(
    ("text", "read_as", "expected"),
    [
        ("amar taka chole gese", Language.BANGLA, Language.BANGLISH),
        ("amar taka chole gese", Language.BANGLISH, Language.BANGLISH),
        ("My money is gone", Language.ENGLISH, Language.ENGLISH),
        ("আমার টাকা চলে গেছে, TX-1000001", Language.ENGLISH, Language.BANGLA),
    ],
)
def test_people_get_answers_in_the_script_they_wrote_in(text, read_as, expected):
    assert _by_script(text, read_as) == expected


@pytest.mark.parametrize(
    ("text", "amount"),
    [
        ("85 hajar taka nai", 85_000),
        ("1,30,000 taka", 130_000),
        ("about 30 thousand", 30_000),
        ("২ লাখ টাকা", 200_000),
        ("TX-1234567 from BC-1234", None),
        ("50 taka", None),
    ],
)
def test_amounts_are_read_the_way_people_write_them(text, amount):
    assert largest_amount(text) == amount


@pytest.mark.parametrize(
    "phone",
    [
        "01712345678",
        "01712-345678",
        "01712 345 678",
        "(017) 1234-5678",
        "01XXX-220871",
        "1712345678",
        "+8801712345678",
        "+880 1712-345678",
        "+88 01712 345678",
        "০১৭১২-৩৪৫৬৭৮",
        "+92 300 1234567",
    ],
)
def test_a_phone_number_is_no_sum_of_money(phone):
    assert amounts_in(f"They called from {phone}") == []
    assert amounts_in(f"9,000 taka {phone} number e gese") == [9_000]
    assert amounts_in(f"{phone} 15000 taka") == [15_000]


@pytest.mark.parametrize("text", ["15000 20000", "15000-20000", "15000 and then 20000"])
def test_two_sums_in_a_row_are_no_phone_number(text):
    assert amounts_in(text) == [15_000, 20_000]


@pytest.mark.parametrize(
    ("story", "paid_knowingly", "settled"),
    [
        (Story.TRICKED, True, Story.DISPUTE),
        (Story.TRICKED, False, Story.TRICKED),
        (Story.UNAUTHORISED, True, Story.UNAUTHORISED),
    ],
)
def test_a_bad_purchase_is_a_quarrel_even_when_the_model_calls_it_a_trick(story, paid_knowingly, settled):
    assert _settled_story(AnswerReading(story=story, paid_knowingly=paid_knowingly, summary="")) == settled


def test_ids_from_a_scan_are_found_in_any_spelling():
    assert find_ids(TRANSFER_ID, " tx-1000001 ", "TX – ১০০০০০২", "no id") == ["TX-1000001", "TX-1000002"]
    assert find_ids(ACCOUNT_ID, "from bc-0001 to NB - 0002") == ["BC-0001", "NB-0002"]
    assert find_ids(ACCOUNT_ID, "a longer one is DW-12345, and OH-12 is none") == ["DW-12345"]


def test_without_a_model_a_message_about_a_payment_still_opens_a_case():
    assert read_without_model("bhai dekhen to ki holo", "TX-1000001").topic == Topic.THEFT
    assert read_without_model("amar taka atke ache", None).topic == Topic.RELEASE
    assert read_without_model("What are your hours?", None).topic == Topic.QUESTION


def test_without_a_model_people_are_still_answered_in_their_own_language():
    for text, language in {
        "Branch koyta theke khola thakbe?": Language.BANGLISH,
        "amar card kaj kore na, ki korbo": Language.BANGLISH,
        "Is the branch open on Sunday?": Language.ENGLISH,
        "Where are you? My card is not working.": Language.ENGLISH,
        "শাখা কখন খুলবে?": Language.BANGLA,
    }.items():
        assert read_without_model(text, None).language == language, text
