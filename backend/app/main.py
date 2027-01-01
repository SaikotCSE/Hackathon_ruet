"""The application: one process that receives events, works on cases and serves the portals."""

import asyncio
import logging
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from alembic import command
from alembic.config import Config as AlembicConfig
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.city.client import CityClient
from app.city.event_route import router as event_router
from app.config import get_settings
from app.db import Database
from app.engine.run import Services
from app.engine.worker import Engine
from app.llm.recorder import Llm
from app.llm.router import GeminiRouter
from app.portal.admin_routes import router as admin_router
from app.portal.auth_routes import router as auth_router
from app.portal.case_routes import router as case_router
from app.portal.correction_routes import router as correction_router
from app.portal.document_routes import router as document_router
from app.portal.notice_routes import router as notice_router
from app.privacy import configure_logging
from app.seed import seed

log = logging.getLogger(__name__)

_ALEMBIC_INI = Path(__file__).resolve().parents[1] / "alembic.ini"


async def migrate(db: Database) -> None:
    """Bring the tables up to date. Costs one small query when there is nothing to do."""

    def upgrade(connection) -> None:
        config = AlembicConfig(_ALEMBIC_INI)
        newest = ScriptDirectory.from_config(config).get_current_head()
        if MigrationContext.configure(connection).get_current_revision() != newest:
            log.info("migrating the database to %s", newest)
            config.attributes["connection"] = connection
            command.upgrade(config, "head")

    async with db.engine.begin() as connection:
        await connection.run_sync(upgrade)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    started = time.monotonic()
    db = Database(settings.database_url)
    await migrate(db)
    await seed(db, settings)
    city = CityClient(settings.city_url, settings.city_key)
    async with httpx.AsyncClient(http2=False, limits=httpx.Limits(max_connections=20)) as http:
        llm = Llm(GeminiRouter(http, settings.gemini_keys, settings.gemini_models), db)
        await llm.restore_usage()
        services = Services(db=db, city=city, llm=llm, http=http)
        engine = Engine(services)
        app.state.settings, app.state.db, app.state.services = settings, db, services
        app.state.engine, app.state.inbox = engine, engine.inbox
        await engine.resume()
        log.info("ready in %.1f s, commit %s", time.monotonic() - started, settings.render_git_commit[:7])
        yield
        await engine.stop()
    await city.close()
    await db.close()


def create_app() -> FastAPI:
    configure_logging()
    # Without redirects, POST /events/ is an honest 404 instead of a silent 307.
    app = FastAPI(title="Golden Hour", lifespan=lifespan, redirect_slashes=False, docs_url="/api/docs", redoc_url=None)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=get_settings().allowed_origins,
        allow_methods=["*"],
        allow_headers=["Authorization", "Content-Type"],
    )
    for router in (
        event_router,
        auth_router,
        case_router,
        notice_router,
        document_router,
        correction_router,
        admin_router,
    ):
        app.include_router(router)

    @app.get("/healthz", tags=["service"])
    async def healthz() -> dict[str, str]:
        """Never touches the database: a slow database must not get the whole service restarted."""
        await asyncio.sleep(0)
        return {"status": "ok"}

    return app


app = create_app()
