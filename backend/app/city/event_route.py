"""`POST /events`: check the key, save the event, answer. All work happens afterwards."""

import hmac
import logging

from fastapi import APIRouter, HTTPException, Request, status
from sqlalchemy.exc import SQLAlchemyError

log = logging.getLogger(__name__)
router = APIRouter(tags=["city"])


@router.post("/events")
async def receive_event(request: Request) -> dict[str, str]:
    expected = f"Bearer {request.app.state.settings.city_key}"
    if not hmac.compare_digest(request.headers.get("authorization", "").encode(), expected.encode()):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Wrong or missing key.")
    try:
        event = await request.json()
    except ValueError:
        event = None
    if isinstance(event, dict) and event.get("kind") == "CONNECTION_CHECK":
        return {"status": "connected"}
    if not isinstance(event, dict) or not {"run_id", "n", "kind", "at"} <= event.keys():
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Not a Byte City event.")
    try:
        is_new = await request.app.state.inbox.store(event)
    except (SQLAlchemyError, OSError) as error:
        # Without a 200 the city sends the event again, so nothing is lost while the database is away.
        log.warning("could not store event %s: %s", event["n"], type(error).__name__)
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Send this event again.") from error
    return {"status": "stored" if is_new else "already stored"}
