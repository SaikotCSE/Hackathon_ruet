from app.config import Settings
from app.portal.case_routes import server_name


def test_values_pasted_with_spaces_and_slashes_still_work():
    settings = Settings(
        _env_file=None, city_url=" https://city.example.test/ ", city_key="key \n", gemini_api_keys="a, b,"
    )
    assert (settings.city_url, settings.city_key) == ("https://city.example.test", "key")
    assert settings.gemini_keys == ["a", "b"]


def test_the_next_line_of_the_file_was_pasted_along():
    settings = Settings(
        _env_file=None,
        city_url="https://city.example.test/\nCITY_KEY=key",
        city_key="key\r\nOTHER=1",
        gemini_api_keys="'first-key', se.cond_key # spare,,\u200bthird-key\nOTHER=1",
    )
    assert (settings.city_url, settings.city_key) == ("https://city.example.test", "key")
    assert settings.gemini_keys == ["first-key", "se.cond_key", "third-key"]


def test_every_form_of_a_postgres_address_works():
    for prefix in ("postgres://", "postgresql://"):
        url = Settings(_env_file=None, database_url=f"{prefix}user:word@host/name?sslmode=require").database_url
        assert url == "postgresql+asyncpg://user:word@host/name?ssl=require"


def test_runs_say_where_they_came_from():
    assert server_name("http://localhost:12027") == "Test Runner"
    assert server_name("https://some-words.trycloudflare.com") == "Test Runner"
    assert server_name("https://city.example.test") == "Evaluator"
