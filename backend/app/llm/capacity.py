"""Remembers which models answer and how much quota each key has left.

Google applies limits per project and doesn't publish them, so we learn them from its replies.
"""

import time
from collections import defaultdict, deque
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from app.llm.gemini import GeminiError, KeyRejected, QuotaExceeded

_PACIFIC = ZoneInfo("America/Los_Angeles")
_FAILURES_BEFORE_SKIP = 2
_FIRST_SKIP_SECONDS = 60.0
_LONGEST_SKIP_SECONDS = 300.0
# Below this share of the daily limit, a model is kept for freeze decisions.
_RESERVED_SHARE = 0.25


def seconds_until_daily_reset() -> float:
    """Daily quotas reset at midnight Pacific time, which is 2:00 PM in Dhaka in winter."""
    now = datetime.now(_PACIFIC)
    midnight = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return (midnight - now).total_seconds()


class ModelHealth:
    """Skips a model that keeps failing, for longer each time it fails its retest."""

    def __init__(self) -> None:
        self._failures = 0
        self._skips = 0
        self._skip_until = 0.0

    @property
    def available(self) -> bool:
        return self._skips == 0

    @property
    def due_for_retest(self) -> bool:
        return not self.available and time.monotonic() >= self._skip_until

    def succeeded(self) -> None:
        self._failures = self._skips = 0

    def failed(self) -> None:
        self._failures += 1
        if self._failures >= _FAILURES_BEFORE_SKIP or self._skips:
            self.postpone()

    def postpone(self) -> None:
        seconds = min(_FIRST_SKIP_SECONDS * 2**self._skips, _LONGEST_SKIP_SECONDS)
        self._skips += 1
        self._skip_until = time.monotonic() + seconds


class KeyPool:
    """Picks the key with the most room for a model, and rests the ones that hit a limit."""

    def __init__(self, keys: list[str]) -> None:
        self._keys = keys
        self._rejected: set[int] = set()
        self._rest_until: dict[tuple[int, str], float] = {}
        self._recent: dict[tuple[int, str], deque[float]] = defaultdict(deque)
        self._today: dict[tuple[int, str], int] = defaultdict(int)
        self._daily_limit: dict[str, int] = {}

    def __len__(self) -> int:
        return len(self._keys)

    def secret(self, index: int) -> str:
        return self._keys[index]

    def restore_usage(self, index: int, model: str, calls_today: int) -> None:
        """Called at startup, so a restart doesn't forget what we already spent today."""
        self._today[index, model] = calls_today

    def choose(self, model: str) -> int | None:
        now = time.monotonic()
        usable = [
            index
            for index in range(len(self._keys))
            if index not in self._rejected and self._rest_until.get((index, model), 0.0) <= now
        ]
        return min(usable, key=lambda index: self._load(index, model, now), default=None)

    def used(self, index: int, model: str) -> None:
        self._recent[index, model].append(time.monotonic())
        self._today[index, model] += 1

    def record_error(self, index: int, model: str, error: GeminiError) -> None:
        if isinstance(error, KeyRejected):
            self._rejected.add(index)
        elif isinstance(error, QuotaExceeded):
            rest = seconds_until_daily_reset() if error.daily else error.retry_after
            self._rest_until[index, model] = time.monotonic() + rest
            if error.daily and error.limit:
                self._daily_limit[model] = error.limit

    def running_low(self, model: str) -> bool:
        """True once the known daily limit is nearly used up across all working keys."""
        limit = self._daily_limit.get(model)
        if limit is None:
            return False
        working = [index for index in range(len(self._keys)) if index not in self._rejected]
        used = sum(min(self._today[index, model], limit) for index in working)
        return used > limit * len(working) * (1 - _RESERVED_SHARE)

    def _load(self, index: int, model: str, now: float) -> tuple[int, int]:
        recent = self._recent[index, model]
        while recent and recent[0] < now - 60:
            recent.popleft()
        return len(recent), self._today[index, model]
