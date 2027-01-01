"""The report that ends a case, for an officer in a hurry: one labelled line for each thing they need to know.

It is put together from recorded facts. A model used to word it, and sometimes mixed up whose account was whose.
"""

from app.engine.casefile import CaseFile
from app.engine.tables import Action, Freeze, Message
from app.engine.timeline import taka
from app.engine.trace import CASH, SMALL_PAYMENT, Hop, Trace

# What each outcome is called, and what it leaves to the bank.
_OUTCOMES = {
    "recovered": ("Recovered", "Decide on returning the frozen money to the customer."),
    "partial": (
        "Partly recovered",
        "Decide on returning the frozen part to the customer. The trail shows where the rest went.",
    ),
    "lost": ("Lost", "Nothing is left to freeze. The trail is ready for the police."),
    "spent": ("Spent at an honest business", "Nothing was frozen, because an honest business may keep its income."),
    "rejected": ("No theft found", "Nobody's money is frozen in this case. Look again if there is new proof."),
    "not_found": ("Payment not found", "Look again if the customer finds the payment's id."),
    "private": (
        "Nothing shared",
        "Call the account's owner on the registered phone. The caller may be worried for a good reason.",
    ),
    "shared": ("Identity proven", "Nothing to do. The caller proved that they may hear about the account."),
    "no_freeze": ("Nothing was frozen", "Nothing to do."),
    "released": ("Money released", "Nothing to do. The owner can use the money again."),
    "release_refused": ("Release refused", "Look again if the owner brings proof from the sender."),
}


def outcome_name(outcome: str) -> str:
    return _OUTCOMES[outcome][0]


def write_report(file: CaseFile, outcome: str, trace: Trace | None, reasons: list[str]) -> str:
    name, next_step = _OUTCOMES[outcome]
    lines = [f"Outcome: {name}."]
    lines += [_claim(message) for message in file.messages]
    lines += [_judgement(ref, verdict) for ref, verdict in file.case.facts.get("verdicts", {}).items()]
    if reasons:
        lines.append(f"Records: {' '.join(reasons)}")
    if trace:
        lines += _trail(trace)
    lines += _frozen(file.freezes)
    lines += _refusals(file.actions)
    if file.case.unsure:
        lines.append(f"Not sure: {file.case.unsure}")
    lines.append(f"Next: {next_step}")
    return "\n".join(lines)


def _claim(message: Message) -> str:
    reading = message.reading or {}
    who = " by someone else" if reading.get("for_someone_else") else ""
    return f"Claim at {message.at:%H:%M}{who}: {reading.get('summary', '(not read)')}"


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


def _refusals(actions: list[Action]) -> list[str]:
    names = {"REQUEST_FREEZE": "freeze request", "CONFIRM_FREEZE": "confirmation", "RELEASE_FREEZE": "release request"}
    return [
        f"Refused: {action.bank or 'The city'} refused our {names.get(action.type, _plain(action.type))} "
        f"({_plain(action.result.get('reason') or 'no reason given')})."
        for action in actions
        if (action.result or {}).get("status") in ("REJECTED", "REFUSED")
    ]


def _plain(code: str) -> str:
    return code.replace("_", " ").lower()
