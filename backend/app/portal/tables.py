"""Who may use the portal, and the notices banks write there."""

from datetime import datetime
from enum import StrEnum

from sqlalchemy import ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base, utc_now


class BankStatus(StrEnum):
    """Controls the portal only. The AI handles a bank's cases whatever its status is."""

    NOT_JOINED = "not_joined"
    PENDING = "pending"
    APPROVED = "approved"
    SUSPENDED = "suspended"


class Role(StrEnum):
    ADMIN = "admin"
    OFFICER = "officer"


class Bank(Base):
    __tablename__ = "banks"

    id: Mapped[str] = mapped_column(String(8), primary_key=True)
    name: Mapped[str]
    account_prefix: Mapped[str] = mapped_column(String(8))
    status: Mapped[str] = mapped_column(default=BankStatus.NOT_JOINED)
    status_changed_at: Mapped[datetime] = mapped_column(default=utc_now)


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(unique=True)
    password_hash: Mapped[str]
    role: Mapped[str]
    bank_id: Mapped[str | None] = mapped_column(ForeignKey("banks.id"))
    # Each officer is approved separately: joining an approved bank must not be enough to read its cases.
    approved_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(default=utc_now)


class Notice(Base):
    """Helps answer customers' questions. The rule engine never reads this table."""

    __tablename__ = "notices"

    id: Mapped[int] = mapped_column(primary_key=True)
    bank_id: Mapped[str] = mapped_column(ForeignKey("banks.id"), index=True)
    title: Mapped[str]
    body: Mapped[str]
    updated_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(default=utc_now, onupdate=utc_now)
