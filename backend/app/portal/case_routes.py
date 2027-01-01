"""Runs, cases, freezes and messages, as the signed-in person may see them."""

from collections import defaultdict
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select

from app.city.tables import RunSession
from app.engine.intake import TOPIC_OF_CASE
from app.engine.lessons import opposite_decision
from app.engine.questions import OWN_ACCOUNT
from app.engine.tables import Case, Correction, Freeze, LlmCall, Message, Step
from app.portal.access import Db, SignedIn, Viewer
from app.portal.tables import Role
from app.portal.visibility import Eyes, Place, eyes_of, place_of, why_visible

router = APIRouter(prefix="/api", tags=["cases"])

# Where a Test Runner can be: on our own computer, or there behind a temporary tunnel.
_LOCAL = ("localhost", "127.0.0.1", "host.docker.internal", ".trycloudflare.com", ".ngrok-free.app", ".loca.lt")


async def inside(viewer: SignedIn) -> Viewer:
    """The administrator, or an officer whose bank is approved and not suspended."""
    if viewer.blocked:
        raise HTTPException(status.HTTP_403_FORBIDDEN, viewer.blocked)
    return viewer


Inside = Annotated[Viewer, Depends(inside)]


def server_name(url: str) -> str:
    return "Test Runner" if (urlsplit(url).hostname or "").endswith(_LOCAL) else "Evaluator"


@router.get("/runs")
async def list_runs(viewer: Inside, db: Db) -> list[dict]:
    """Newest first. Run ids repeat, so the portal uses our own number and shows where each run came from."""
    async with db.transaction() as session:
        runs = await session.scalars(
            select(RunSession).where(RunSession.starts_at.is_not(None)).order_by(RunSession.id.desc()).limit(60)
        )
        return [
            {
                "id": run.id,
                "run_id": run.run_id,
                "server": server_name(run.server),
                "status": run.status,
                "starts_at": run.starts_at,
                "ends_at": run.ends_at,
                "received_at": run.created_at,
            }
            for run in runs
        ]


@router.get("/cases")
async def list_cases(run: int, viewer: Inside, db: Db) -> list[dict]:
    async with db.transaction() as session:
        cases = list(await session.scalars(select(Case).where(Case.session_id == run).order_by(Case.id.desc())))
        freezes = defaultdict(list)
        for freeze in await session.scalars(select(Freeze).where(Freeze.session_id == run)):
            freezes[freeze.case_id].append(freeze)
        query = select(LlmCall.case_id, func.sum(LlmCall.cost_usd)).where(LlmCall.session_id == run)
        costs = dict((await session.execute(query.group_by(LlmCall.case_id))).tuples().all())
    rows = []
    for case in cases:
        place = place_of(viewer, case, freezes[case.id])
        if place is not None:
            eyes = eyes_of(viewer, case, place)
            rows.append(_row(case, freezes[case.id], eyes) | {"cost_usd": costs.get(case.id, 0)})
    return rows


def _row(case: Case, freezes: list[Freeze], eyes: Eyes) -> dict:
    return {
        "id": case.id,
        "city_case_id": case.city_case_id,
        "kind": case.kind,
        "bank": case.bank,
        "place": eyes.place,
        "opened_at": case.opened_at,
        "closed_at": case.closed_at,
        "outcome": case.outcome,
        "summary": eyes.summary(case, freezes),
        "urgent": eyes.urgent(case, freezes),
        "unsure": eyes.read(case.unsure),
        "linked": len(case.facts.get("linked", {})) if not eyes.place.sees_a_part else 0,
    }


@router.get("/cases/{case_id}")
async def read_case(case_id: int, viewer: Inside, db: Db) -> dict:
    async with db.transaction() as session:
        case = await session.get(Case, case_id)
        freezes = list(await session.scalars(select(Freeze).where(Freeze.case_id == case_id).order_by(Freeze.id)))
        place = place_of(viewer, case, freezes) if case else None
        if case is None or place is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "There is no such case.")
        run = await session.get_one(RunSession, case.session_id)
        messages = list(
            await session.scalars(select(Message).where(Message.case_id == case_id).order_by(Message.at, Message.id))
        )
        about_case = Step.case_id == case_id
        about_message = Step.message_row_id.in_([message.id for message in messages])
        steps = list(await session.scalars(select(Step).where(about_case | about_message).order_by(Step.id)))
        calls = list(await session.scalars(select(LlmCall).where(LlmCall.case_id == case_id).order_by(LlmCall.id)))
        corrections = list(
            await session.scalars(select(Correction).where(Correction.case_id == case_id).order_by(Correction.id))
        )
        linked_ids = [int(other) for other in case.facts.get("linked", {})]
        linked = list(await session.scalars(select(Case).where(Case.id.in_(linked_ids)).order_by(Case.id)))
    eyes = eyes_of(viewer, case, place)
    everything = not place.sees_a_part
    return _row(case, freezes, eyes) | {
        "run": {"id": run.id, "run_id": run.run_id, "server": server_name(run.server), "status": run.status},
        "why_visible": why_visible(place, case),
        "messages": [_message(message, eyes) for message in messages] if everything else [],
        "payments": eyes.read(_payments(case, eyes)),
        "release": eyes.read(case.facts.get("release")),
        "can_be_corrected": opposite_decision(case) is not None,
        "money": eyes.money_map(case, freezes),
        "freezes": eyes.freezes(freezes),
        "steps": [view for step in steps if (view := eyes.step(step))],
        "message_to_caller": eyes.read(case.message_to_caller) if everything else None,
        "report_to_bank": eyes.read(case.report_to_bank) if everything else None,
        "cost_usd": sum(call.cost_usd for call in calls),
        "llm_calls": [_call(call) for call in calls] if place == Place.OPERATOR else None,
        "linked_cases": [_link(case, other, viewer, eyes) for other in linked] if everything else [],
        "corrections": [
            {"id": c.id, "should_be": c.verdict, "why": c.lesson, "at": c.created_at}
            for c in corrections
            if c.bank_id == viewer.bank_id or place == Place.OPERATOR
        ],
    }


def _payments(case: Case, eyes: Eyes) -> list[dict]:
    return [
        {"ref": ref, **verdict}
        for ref, verdict in case.facts.get("verdicts", {}).items()
        if eyes.place != Place.MONEY_BANK or ref in eyes.payments
    ]


def _message(message: Message, eyes: Eyes) -> dict:
    """A relative may bank elsewhere. Their words belong to the case, their name to their own bank."""
    reading = message.reading or {}
    own_customer = eyes.place == Place.CUSTOMERS_BANK and message.bank == eyes.bank
    return {
        "id": message.message_id,
        "at": message.at,
        "bank": message.bank,
        "customer": message.customer["name"] if own_customer else None,
        "text": eyes.read(message.text) if eyes.place == Place.CUSTOMERS_BANK else None,
        "files": [file["name"] for file in message.attachments],
        "topic": reading.get("topic"),
        "summary": eyes.read(reading.get("summary")),
        "for_someone_else": bool(reading.get("for_someone_else")),
        "gave_orders": bool(reading.get("tries_to_instruct_system")),
        "reply": eyes.read(message.reply),
        "replied_at": message.replied_at,
    }


def _call(call: LlmCall) -> dict:
    return {
        "purpose": call.purpose,
        "model": call.model,
        "outcome": call.outcome,
        "seconds": call.seconds,
        "cost_usd": call.cost_usd,
    }


def _link(case: Case, other: Case, viewer: Viewer, eyes: Eyes) -> dict:
    """Another bank's case is named, so the officer knows it exists, but can't be opened."""
    may_open = viewer.role == Role.ADMIN or other.bank == viewer.bank_id
    return {
        "id": other.id if may_open else None,
        "city_case_id": other.city_case_id,
        "bank": other.bank,
        "shared_accounts": eyes.read(case.facts["linked"][str(other.id)]),
        "outcome": other.outcome,
    }


@router.get("/freezes")
async def list_freezes(run: int, viewer: Inside, db: Db) -> list[dict]:
    """Freezes on the bank's own accounts, and those placed for its customers."""
    async with db.transaction() as session:
        cases = {c.id: c for c in await session.scalars(select(Case).where(Case.session_id == run))}
        by_case = defaultdict(list)
        rows = await session.scalars(select(Freeze).where(Freeze.session_id == run).order_by(Freeze.id.desc()))
        for freeze in rows:
            by_case[freeze.case_id].append(freeze)
    visible = []
    for case_id, freezes in by_case.items():
        case = cases[case_id]
        place = place_of(viewer, case, freezes)
        if place is not None:
            extra = {"city_case_id": case.city_case_id, "place": place}
            visible += [view | extra for view in eyes_of(viewer, case, place).freezes(freezes)]
    return visible


@router.get("/messages")
async def list_messages(run: int, viewer: Inside, db: Db) -> list[dict]:
    """Everything that customers wrote, with our answers. A bank sees only its own customers."""
    async with db.transaction() as session:
        query = select(Message).where(Message.session_id == run).order_by(Message.id.desc())
        if viewer.role != Role.ADMIN:
            query = query.where(Message.bank == viewer.bank_id)
        messages = list(await session.scalars(query))
        answers = {}
        ids = [message.id for message in messages]
        for step in await session.scalars(select(Step).where(Step.message_row_id.in_(ids)).order_by(Step.id)):
            if step.kind == "reply":
                answers[step.message_row_id] = step
        cases = {c.id: c for c in await session.scalars(select(Case).where(Case.session_id == run))}
    place = Place.OPERATOR if viewer.role == Role.ADMIN else Place.CUSTOMERS_BANK
    eyes = Eyes(place, viewer.bank_id)
    rows = []
    for message in messages:
        case, answer = cases.get(message.case_id), answers.get(message.id)
        may_open = case is not None and place_of(viewer, case, []) is not None
        sources = answer.documents if answer else []
        is_private = place == Place.OPERATOR and OWN_ACCOUNT in sources
        rows.append(
            _message(message, eyes)
            | ({"topic": TOPIC_OF_CASE[case.kind]} if case else {})
            | ({"reply": None} if is_private else {})
            | {
                "reply_is_private": is_private,
                "case_id": case.id if may_open else None,
                "in_case": case is not None,
                "sources": sources,
                "unsure": answer.unsure if answer else None,
            }
        )
    return rows
