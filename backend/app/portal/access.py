"""Works out who is calling and what they may open. Every portal route depends on this file."""

from dataclasses import dataclass
from datetime import timedelta
from typing import Annotated

import jwt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.config import Settings, get_settings
from app.db import Database, utc_now
from app.portal.tables import Bank, BankStatus, Role, User

_ALGORITHM = "HS256"
_bearer = HTTPBearer(auto_error=False)


@dataclass(frozen=True)
class Viewer:
    user_id: int
    email: str
    role: str
    bank_id: str | None
    bank_name: str | None
    # Why the portal is closed to this person, or None when it is open.
    blocked: str | None


def get_db(request: Request) -> Database:
    return request.app.state.db


Db = Annotated[Database, Depends(get_db)]
Config = Annotated[Settings, Depends(get_settings)]


def issue_token(user_id: int, settings: Settings) -> str:
    """The token only says who you are. Role, bank and approval are read fresh on each request."""
    now = utc_now()
    claims = {"sub": str(user_id), "iat": now, "exp": now + timedelta(minutes=settings.jwt_expire_minutes)}
    return jwt.encode(claims, settings.jwt_secret, algorithm=_ALGORITHM)


async def signed_in(
    db: Db,
    settings: Config,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> Viewer:
    unauthorized = HTTPException(status.HTTP_401_UNAUTHORIZED, "Please sign in.")
    if credentials is None:
        raise unauthorized
    try:
        claims = jwt.decode(credentials.credentials, settings.jwt_secret, algorithms=[_ALGORITHM])
    except jwt.InvalidTokenError:
        raise unauthorized from None
    async with db.transaction() as session:
        user = await session.get(User, int(claims["sub"]))
        bank = await session.get(Bank, user.bank_id) if user and user.bank_id else None
    if user is None:
        raise unauthorized
    return viewer_of(user, bank)


def viewer_of(user: User, bank: Bank | None) -> Viewer:
    return Viewer(
        user_id=user.id,
        email=user.email,
        role=user.role,
        bank_id=user.bank_id,
        bank_name=bank.name if bank else None,
        blocked=_reason_blocked(user, bank),
    )


def _reason_blocked(user: User, bank: Bank | None) -> str | None:
    if user.role == Role.ADMIN:
        return None
    if bank is not None and bank.status == BankStatus.SUSPENDED:
        return "suspended"
    if bank is None or bank.status != BankStatus.APPROVED or user.approved_at is None:
        return "waiting_for_approval"
    return None


async def admin_only(viewer: Annotated[Viewer, Depends(signed_in)]) -> Viewer:
    if viewer.role != Role.ADMIN:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the service administrator can do this.")
    return viewer


async def active_officer(viewer: Annotated[Viewer, Depends(signed_in)]) -> Viewer:
    if viewer.role != Role.OFFICER:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only a bank's fraud officer can do this.")
    if viewer.blocked:
        raise HTTPException(status.HTTP_403_FORBIDDEN, viewer.blocked)
    return viewer


SignedIn = Annotated[Viewer, Depends(signed_in)]
Admin = Annotated[Viewer, Depends(admin_only)]
Officer = Annotated[Viewer, Depends(active_officer)]
