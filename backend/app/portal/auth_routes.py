"""Sign-up, sign-in and "who am I"."""

import time
from collections import defaultdict, deque
from typing import Annotated

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.portal.access import Config, Db, SignedIn, Viewer, issue_token, viewer_of
from app.portal.passwords import hash_password, verify_password
from app.portal.tables import Bank, BankStatus, Role, User

router = APIRouter(prefix="/api/auth", tags=["sign-in"])

Email = Annotated[str, StringConstraints(strip_whitespace=True, to_lower=True, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")]


class SignUp(BaseModel):
    email: Email
    password: str = Field(min_length=8, max_length=200)
    bank_id: str


class SignIn(BaseModel):
    email: Email
    password: str = Field(max_length=200)


class Session(BaseModel):
    token: str
    viewer: Viewer


class GuessLimit:
    """Slows down password guessing: ten wrong passwords for one account in five minutes."""

    def __init__(self, allowed: int = 10, seconds: float = 300) -> None:
        self._allowed = allowed
        self._seconds = seconds
        self._failures: dict[str, deque[float]] = defaultdict(deque)

    def check(self, email: str) -> None:
        failures = self._failures[email]
        while failures and failures[0] < time.monotonic() - self._seconds:
            failures.popleft()
        if len(failures) >= self._allowed:
            raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many attempts. Try again in a few minutes.")

    def wrong(self, email: str) -> None:
        self._failures[email].append(time.monotonic())

    def right(self, email: str) -> None:
        self._failures.pop(email, None)


_limit = GuessLimit()


@router.post("/sign-up", status_code=status.HTTP_201_CREATED)
async def sign_up(form: SignUp, db: Db) -> dict[str, str]:
    """Creates an officer who can see nothing until the administrator approves them."""
    password_hash = await hash_password(form.password)
    try:
        async with db.transaction() as session:
            bank = await session.get(Bank, form.bank_id, with_for_update=True)
            if bank is None:
                raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Choose one of the listed banks.")
            session.add(User(email=form.email, password_hash=password_hash, role=Role.OFFICER, bank_id=bank.id))
            if bank.status == BankStatus.NOT_JOINED:
                bank.status = BankStatus.PENDING
    except IntegrityError:
        raise HTTPException(status.HTTP_409_CONFLICT, "This email is already registered.") from None
    return {"status": "waiting_for_approval"}


@router.post("/sign-in")
async def sign_in(form: SignIn, db: Db, settings: Config) -> Session:
    _limit.check(form.email)
    async with db.transaction() as session:
        user = await session.scalar(select(User).where(User.email == form.email))
        bank = await session.get(Bank, user.bank_id) if user and user.bank_id else None
    if not await verify_password(form.password, user.password_hash if user else None) or user is None:
        _limit.wrong(form.email)
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Wrong email or password.")
    _limit.right(form.email)
    return Session(token=issue_token(user.id, settings), viewer=viewer_of(user, bank))


@router.get("/me")
async def me(viewer: SignedIn) -> Viewer:
    return viewer


@router.get("/banks")
async def banks_to_choose(db: Db) -> list[dict[str, str]]:
    """Names only, for the sign-up form."""
    async with db.transaction() as session:
        banks = await session.scalars(select(Bank).order_by(Bank.name))
        return [{"id": bank.id, "name": bank.name} for bank in banks]
