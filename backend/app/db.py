"""Database engine, sessions and the base class of every table."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta, timezone

from sqlalchemy import DateTime, TypeDecorator
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

# Byte City keeps Bangladesh time, and its banks' rules name hours of the day.
CITY_TIMEZONE = timezone(timedelta(hours=6))


class CityTime(TypeDecorator):
    """Postgres returns every time in UTC. We read them all as city time, so 23:30 means 23:30."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_result_value(self, value: datetime | None, dialect) -> datetime | None:
        return value.astimezone(CITY_TIMEZONE) if value else None


class Base(DeclarativeBase):
    type_annotation_map = {
        dict: JSONB,
        list: JSONB,
        datetime: CityTime,
    }


def utc_now() -> datetime:
    return datetime.now(UTC)


class Database:
    """Owns the connection pool. Small, because the free Postgres plan is small too."""

    def __init__(self, url: str) -> None:
        self.engine: AsyncEngine = create_async_engine(
            url, pool_size=8, max_overflow=4, pool_pre_ping=True, pool_recycle=300
        )
        self._sessions = async_sessionmaker(self.engine, expire_on_commit=False)

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[AsyncSession]:
        """Commits when the block succeeds, rolls back when it raises."""
        async with self._sessions() as session, session.begin():
            yield session

    async def close(self) -> None:
        await self.engine.dispose()
