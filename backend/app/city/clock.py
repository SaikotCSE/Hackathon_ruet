"""City time. One city minute lasts a fixed number of real seconds during a run."""

from dataclasses import dataclass
from datetime import datetime, timedelta

from app.db import utc_now


@dataclass(frozen=True)
class CityClock:
    city: datetime
    real: datetime
    seconds_per_minute: float

    def now(self) -> datetime:
        """The city's time at this moment."""
        minutes = (utc_now() - self.real).total_seconds() / self.seconds_per_minute
        return self.city + timedelta(minutes=minutes)

    def seconds_until(self, city_time: datetime) -> float:
        """Real seconds until the city reaches this time. Negative when it has passed."""
        return (city_time - self.now()).total_seconds() / 60 * self.seconds_per_minute
