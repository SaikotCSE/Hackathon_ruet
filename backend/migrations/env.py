"""Alembic runs inside the app at startup, on the app's own connection, or from the command line."""

import asyncio

from alembic import context
from sqlalchemy import Connection

from app.config import get_settings
from app.db import Base, Database
from app.tables import ALL_TABLES

assert ALL_TABLES  # importing them is what registers them


def run(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=Base.metadata)
    with context.begin_transaction():
        context.run_migrations()


async def run_from_command_line() -> None:
    db = Database(get_settings().database_url)
    async with db.engine.begin() as connection:
        await connection.run_sync(run)
    await db.close()


if connection := context.config.attributes.get("connection"):
    run(connection)
else:
    asyncio.run(run_from_command_line())
