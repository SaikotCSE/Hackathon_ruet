"""A bank's own notices. Answers read this table directly, so a change counts from the next answer."""

from datetime import datetime

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.portal.access import Db, Officer, Viewer
from app.portal.tables import Notice

router = APIRouter(prefix="/api/bank/notices", tags=["notices"])


class NoticeText(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    body: str = Field(min_length=1, max_length=2000)


class NoticeView(NoticeText):
    model_config = ConfigDict(from_attributes=True)

    id: int
    updated_at: datetime


@router.get("")
async def list_notices(officer: Officer, db: Db) -> list[NoticeView]:
    async with db.transaction() as session:
        rows = await session.scalars(
            select(Notice).where(Notice.bank_id == officer.bank_id).order_by(Notice.updated_at.desc())
        )
        return [NoticeView.model_validate(row) for row in rows]


@router.post("", status_code=status.HTTP_201_CREATED)
async def add_notice(text: NoticeText, officer: Officer, db: Db) -> NoticeView:
    async with db.transaction() as session:
        notice = Notice(bank_id=officer.bank_id, updated_by=officer.user_id, **text.model_dump())
        session.add(notice)
        await session.flush()
        return NoticeView.model_validate(notice)


@router.put("/{notice_id}")
async def replace_notice(notice_id: int, text: NoticeText, officer: Officer, db: Db) -> NoticeView:
    async with db.transaction() as session:
        notice = await _own_notice(session, notice_id, officer)
        notice.title, notice.body, notice.updated_by = text.title, text.body, officer.user_id
        await session.flush()
        return NoticeView.model_validate(notice)


@router.delete("/{notice_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_notice(notice_id: int, officer: Officer, db: Db) -> None:
    async with db.transaction() as session:
        await session.delete(await _own_notice(session, notice_id, officer))


async def _own_notice(session: AsyncSession, notice_id: int, officer: Viewer) -> Notice:
    notice = await session.get(Notice, notice_id)
    if notice is None or notice.bank_id != officer.bank_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Notice not found.")
    return notice
