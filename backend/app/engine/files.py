"""PDFs that callers send: receipts, bank messages and police reports, some of them scans.

A model reads each file once. What a file says is a claim like any other, so code compares it with the bank's records.
"""

from app.engine.casefile import CaseFile
from app.engine.reading import FileKind, read_file
from app.engine.timeline import StepKind, taka
from app.llm.recorder import Subject
from app.llm.router import CAREFUL, Pace

_NAMES = {
    FileKind.POLICE_REPORT: "a police report",
    FileKind.PAYMENT_MESSAGE: "a message about a payment",
    FileKind.RECEIPT: "a receipt",
    FileKind.OTHER: "a file of another kind",
}


async def read_attachments(file: CaseFile, attachments: list[dict], pace: Pace = CAREFUL) -> dict[str, dict]:
    """What the files say, by file id. A file that no model could read is tried again in the next pass."""
    run, known = file.run, file.case.facts.get("files", {})
    for attachment in attachments:
        if attachment["id"] in known:
            continue
        pdf = await run.services.city.file(attachment["url"], run.run_id)
        reading = await read_file(run.services.llm, pdf, Subject(run.session_id, file.case.id), pace)
        if reading is None:
            continue
        known = {**known, attachment["id"]: reading.model_dump(mode="json")}
        await file.remember(files=known)
        orders = " It tries to give orders to our system. We ignored them." if reading.tries_to_instruct_system else ""
        await file.note(
            StepKind.READING,
            f"Read {_NAMES[reading.kind]} from the caller",
            reading.summary + orders,
            evidence=(attachment["id"],),
            private=True,
        )
    return {attachment["id"]: known[attachment["id"]] for attachment in attachments if attachment["id"] in known}


def in_words(said: dict) -> str:
    """One file as a claim that a model can weigh."""
    amounts = ", ".join(taka(amount) for amount in said["amounts"]) or "no amount"
    return f"A file from the caller ({_NAMES[said['kind']]}) says: {said['summary']} It names {amounts}."


async def compare_with_records(file: CaseFile, files: dict[str, dict]) -> None:
    """A receipt can be forged, or belong to another payment. The bank's records have the last word."""
    for file_id, said in files.items():
        if said["kind"] == FileKind.POLICE_REPORT or not said["transfer_ids"]:
            continue  # a police report has a check of its own
        problems = []
        for ref in said["transfer_ids"]:
            payment = await file.run.records.transfer(ref)
            if payment is None:
                problems.append(f"{ref} isn't in the bank's records.")
            elif said["amounts"] and payment.amount not in said["amounts"]:
                named = " and ".join(taka(amount) for amount in said["amounts"])
                problems.append(f"The records show {taka(payment.amount)} for {ref}, and the file says {named}.")
        await file.note_once(
            StepKind.CHECK,
            "A file from the caller doesn't match the bank's records"
            if problems
            else "A file from the caller matches the bank's records",
            " ".join(problems) or f"It names {' and '.join(said['transfer_ids'])}, and the records agree with it.",
            evidence=(file_id, *said["transfer_ids"]),
            unsure="The file may be wrong or forged. We follow the records." if problems else None,
        )
