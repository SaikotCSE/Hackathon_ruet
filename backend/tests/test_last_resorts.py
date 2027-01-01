from sqlalchemy.exc import OperationalError

from app.city.client import CityError, DidNotHappen, OutcomeUnknown
from app.city.inbox import _storable
from app.engine.reading import Language
from app.engine.templates import _TEXTS, ready_text
from app.engine.worker import _is_out_of_reach


def test_broken_characters_in_a_message_cannot_keep_it_from_being_stored():
    event = {"text": "taka\x00 nai \ud800", "customer": {"accounts": ["BC-0001\x00"]}, "n": 3}
    cleaned = _storable(event)
    assert cleaned["customer"]["accounts"] == ["BC-0001"]
    assert cleaned["text"].encode("utf-8").startswith(b"taka nai")
    assert cleaned["n"] == 3


def test_we_wait_for_the_city_and_the_database_but_not_for_our_own_bugs():
    assert _is_out_of_reach(DidNotHappen("CITY_UNREACHABLE"))
    assert _is_out_of_reach(OutcomeUnknown("CITY_SILENT"))
    assert _is_out_of_reach(OperationalError("select 1", {}, Exception("gone")))
    assert not _is_out_of_reach(CityError("NOT_FOUND"))
    assert not _is_out_of_reach(KeyError("bank"))


def test_every_fixed_reply_exists_in_all_three_languages():
    values = dict.fromkeys(("frozen", "stolen", "amount", "count", "balance", "payments"), "7")
    for name in _TEXTS:
        replies = {ready_text(name, language, **values) for language in Language}
        assert len(replies) == 3
        assert not any("{" in reply for reply in replies)
