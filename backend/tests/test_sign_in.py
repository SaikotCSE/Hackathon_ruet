import pytest
from fastapi import HTTPException

from app.portal.auth_routes import GuessLimit


def test_many_people_can_share_a_login_but_nobody_can_guess_forever():
    limit = GuessLimit(allowed=3)
    for _ in range(50):
        limit.check("shared@example.test")
        limit.right("shared@example.test")
    for _ in range(3):
        limit.check("guessed@example.test")
        limit.wrong("guessed@example.test")
    with pytest.raises(HTTPException):
        limit.check("guessed@example.test")
    limit.check("shared@example.test")


def test_a_right_password_forgets_the_wrong_ones():
    limit = GuessLimit(allowed=2)
    limit.wrong("officer@example.test")
    limit.right("officer@example.test")
    limit.wrong("officer@example.test")
    limit.check("officer@example.test")
