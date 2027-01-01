"""Loads the prepared bank documents and the freezing rules taken from them."""

import json
from datetime import date
from functools import lru_cache
from pathlib import Path

from pydantic import BaseModel

from app.rules.model import RuleBook

KNOWLEDGE = Path(__file__).resolve().parents[2] / "knowledge"
CITY_OFFICE = "CITY"


class LibraryDocument(BaseModel):
    id: str
    issuer: str
    title: str
    issued: date
    effective: date
    replaces: str | None
    is_pdf: bool
    text: str


@lru_cache
def base_rules() -> RuleBook:
    return RuleBook.model_validate_json((KNOWLEDGE / "rules.json").read_text(encoding="utf-8"))


@lru_cache
def library() -> tuple[LibraryDocument, ...]:
    rows = json.loads((KNOWLEDGE / "library.json").read_text(encoding="utf-8"))
    return tuple(LibraryDocument.model_validate(row) for row in rows)


def documents_in_force(bank_id: str, on: date, withdrawn: frozenset[str] = frozenset()) -> list[LibraryDocument]:
    """The bank's own documents and the City Banking Office's. City Notice 1 gives nobody else authority."""
    official = [
        doc
        for doc in library()
        if doc.issuer in (bank_id, CITY_OFFICE) and doc.effective <= on and doc.id not in withdrawn
    ]
    replaced = {doc.replaces for doc in official}
    return [doc for doc in official if doc.id not in replaced]


def documents_for_answers(
    bank_id: str, on: date, withdrawn: frozenset[str] = frozenset(), added: list[LibraryDocument] | None = None
) -> list[LibraryDocument]:
    """What customers may hear about: also what was announced and hasn't started, because they ask about the future.

    `added` arrived during the run, in this order. Each document takes the place of the one that it replaces.
    """
    newest: dict[str, LibraryDocument] = {}
    for doc in added or []:
        newest.pop(doc.replaces, None)
        newest[doc.id] = doc
    in_force = documents_in_force(bank_id, on, withdrawn)
    announced = [
        doc
        for doc in library()
        if doc.issuer == bank_id and doc.issued <= on < doc.effective and doc.id not in withdrawn
    ]
    return [*newest.values(), *in_force, *announced]


def document_from_event(document: dict, withdrawn: str) -> LibraryDocument:
    """A document that a bank sent during a run."""
    return LibraryDocument(
        id=document["id"],
        issuer=document["issuer"],
        title=document["title"],
        issued=document["issued"][:10],
        effective=document["effective"][:10],
        replaces=withdrawn,
        is_pdf=document["body"] is None,
        text=document["body"] or "This document arrived as a PDF. Its text is in the attached file.",
    )
