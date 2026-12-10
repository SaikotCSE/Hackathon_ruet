"""Night Watch HTTP API: GET /health and POST /decide (Problem Statement §5)."""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import time

from dotenv import load_dotenv

load_dotenv()

from fastapi import FastAPI, Request  # noqa: E402
from fastapi.responses import JSONResponse  # noqa: E402

from . import compiler  # noqa: E402
from .session import ACK, SESSIONS, Session  # noqa: E402
from .validate import Invalid, validate  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("nightwatch")

RULES_ACK_WAIT_S = 6.0   # head start given to a compile before ACKing its ruleset


async def _keep_alive(url: str) -> None:
    """Render free instances sleep after 15 idle minutes; ping our own public URL."""
    import httpx
    async with httpx.AsyncClient(timeout=10) as client:
        while True:
            await asyncio.sleep(300)
            with contextlib.suppress(Exception):
                await client.get(url.rstrip("/") + "/health")


@contextlib.asynccontextmanager
async def lifespan(_app: FastAPI):
    official = os.path.join(os.path.dirname(__file__), "official_rules.json")
    seed_file = ",".join(p for p in (official, os.environ.get("NW_SEED_FILE")) if p)
    if seed_file:   # official compiled rules from the docs; NW_SEED_FILE adds local test rules
        for path in seed_file.split(","):
            with open(path, encoding="utf-8") as fh:
                for entry in json.load(fh):
                    compiler.seed(entry["text"], entry["rule"])
        log.info("seeded compiled rules from %s", seed_file)
    task = None
    if os.environ.get("RENDER_EXTERNAL_URL"):
        task = asyncio.create_task(_keep_alive(os.environ["RENDER_EXTERNAL_URL"]))
    yield
    if task:
        task.cancel()


app = FastAPI(title="Night Watch", lifespan=lifespan)


@app.api_route("/health", methods=["GET", "HEAD"])
@app.api_route("/healthz", methods=["GET", "HEAD"])   # Render's default health-check path
async def health():
    return {"status": "ok"}


@app.api_route("/", methods=["GET", "HEAD"])
async def root():
    return {"status": "ok", "service": "night-watch",
            "commit": os.environ.get("RENDER_GIT_COMMIT", "local")[:7]}


@app.post("/decide")
async def decide(request: Request):
    arrived = time.monotonic()
    raw = await request.body()
    try:
        status, body = await _handle(raw, arrived)
    except Exception:
        log.exception("unhandled error")
        status, body = 200, dict(ACK)
    return JSONResponse(body, status_code=status)


async def _handle(raw: bytes, arrived: float) -> tuple[int, dict]:
    try:
        ev, canon = validate(raw, SESSIONS)
    except Invalid as e:
        return e.status, {"error": e.code}

    typ = ev["type"]
    handle = None
    if typ == "SESSION_START":
        sess = SESSIONS.get(ev["session_id"])
        if sess is None:
            sess = Session(ev)
            SESSIONS[ev["session_id"]] = sess
        handle = compiler.start(ev["config"]["rules"])     # compile starts now
    else:
        sess = SESSIONS[ev["session_id"]]
        if typ == "RULES_UPDATE":
            handle = compiler.start(ev["rules"])            # even if it arrived early

    status, body = await sess.submit(ev, canon, arrived)
    if handle is not None and status == 200:
        await handle.wait(arrived + RULES_ACK_WAIT_S)
    return status, body
