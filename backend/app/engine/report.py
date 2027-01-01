"""The report that ends a case, for an officer in a hurry: one labelled line for each thing they need to know.

It is put together from recorded facts. A model used to word it, and sometimes mixed up whose account was whose.
"""

from app.engine.casefile import CaseFile
from app.engine.tables import Freeze, Message
from app.engine.timeline import taka
from app.engine.trace import CASH, SMALL_PAYMENT, Hop, Trace

_NEXT_STEP = {
    "recovered": "Decide on returning the frozen money to the customer.",
    "partial": "Decide on returning the frozen part to the customer. The trail shows where the rest went.",
    "lost": "Nothing is left to freeze. The trail is ready for the police.",
    "spent": "Nothing was frozen, because an honest business may keep its income.",
    "rejected": "Nobody's money is frozen in this case. Look again if the customer brings new proof.",
    "not_found": "Look again if the customer finds the payment's id.",
    "private": "Call the account's owner on the registered phone. The caller may be worried for a good reason.",
    "no_freeze": "Nothing to do.",
    "released": "Nothing to do. The owner can use the money again.",
    "release_refused": "Look again if the owner brings proof from the sender.",
}


def write_report(file: CaseFile, outcome: str, trace: Trace | None, reasons: list[str]) -> str:
    lines = [f"Outcome: {outcome.replace('_', ' ')}."]
    lines += [_claim(message) for message in file.messages]
    lines += [_judgement(ref, verdict) for ref, verdict in file.case.facts.get("verdicts", {}).items()]
    if reasons:
        lines.append(f"Records: {' '.join(reasons)}")
    if trace:
        lines += _trail(trace)
    lines += _frozen(file.freezes)
    refused = [a for a in file.actions if (a.result or {}).get("status") in ("REJECTED", "REFUSED")]
    lines += [f"Refused: {a.bank or 'The city'} said {a.result.get('reason')} to a {_plain(a.type)}." for a in refused]
    if file.case.unsure:
        lines.append(f"Not sure: {file.case.unsure}")
    lines.append(f"Next: {_NEXT_STEP[outcome]}")
    return "\n".join(lines)


def _claim(message: Message) -> str:
    reading = message.reading or {}
    who = "Someone else says for the owner" if reading.get("for_someone_else") else "The customer says"
    return f"Claim: {who} at {message.at:%H:%M}: {reading.get('summary', '(not read)')}"


def _judgement(ref: str, verdict: dict) -> str:
    """The first condition already names the payment, its amount, account and time."""
    found, *others = [condition["reason"] for condition in verdict["conditions"]]
    return f"Decision: {found} We judged it as {_plain(verdict['verdict'])}. {' '.join(others)}"


def _trail(trace: Trace) -> list[str]:
    moved = [_hop(hop) for hop in trace.hops]
    still = [
        f"{taka(holding.remaining)} is still in {account_id}."
        for account_id, holding in trace.holdings.items()
        if holding.remaining >= SMALL_PAYMENT
    ]
    return [f"Trail: {' '.join(moved + still)}"] if moved else []


def _hop(hop: Hop) -> str:
    payment = hop.payment
    if payment.target == CASH:
        where = f"was taken out of {payment.source} in cash"
    else:
        where = f"went from {payment.source} to {payment.target or 'an account we cannot see'}"
    return f"{taka(hop.stolen)} {where} at {payment.at:%H:%M} ({payment.ref})."


def _frozen(freezes: list[Freeze]) -> list[str]:
    states = {
        "ACTIVE": "",
        "UNDER_REVIEW": ", still under review",
        "LAPSED": ", ended before it was confirmed",
        "RELEASED": ", released again",
    }
    return [
        f"Freeze: {taka(f.amount)} in {f.account_id} under {f.basis or 'an unknown document'} "
        f"({f.freeze_id}, {f.kind.lower()}{states.get(f.status, '')})."
        for f in freezes
    ]


def _plain(code: str) -> str:
    return code.replace("_", " ").lower()
