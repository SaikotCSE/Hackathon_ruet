import pytest

from app.engine import actions, worker


@pytest.fixture
def quick(monkeypatch) -> None:
    monkeypatch.setattr(worker, "_RETRY_SECONDS", 0.05)
    monkeypatch.setattr(actions, "_RETRY_AFTER", (0.05,))
