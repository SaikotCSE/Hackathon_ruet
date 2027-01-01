"""Chooses the next request for stolen money, by the rules of the bank that holds it.

A pure function: it gets everything that is known and returns what to ask for next.
"""

from dataclasses import dataclass, field
from datetime import datetime, timedelta

from app.city.records import AccountRecord
from app.engine.tables import Action, ActionStatus, Freeze
from app.engine.timeline import taka
from app.engine.trace import SMALL_PAYMENT, Holding
from app.rules.model import BankRules, Evidence, FreezeRule

_MAX_REQUESTS_PER_ACCOUNT = 6
_UNFINISHED = (ActionStatus.PLANNED, ActionStatus.UNCERTAIN, ActionStatus.STARTED)


@dataclass(frozen=True)
class Planned:
    """An action, why we want it, and the document that allows it."""

    purpose: str
    request: dict
    bank: str | None
    title: str
    detail: str = ""
    evidence: tuple[str, ...] = ()
    documents: tuple[str, ...] = ()


@dataclass(frozen=True)
class Proof:
    """Evidence ids that we can send, by kind."""

    statement: tuple[str, ...] = ()
    police_report: tuple[str, ...] = ()


@dataclass
class MoneyPlan:
    actions: list[Planned] = field(default_factory=list)
    # Proof that a bank wants and we don't have yet.
    missing: set[Evidence] = field(default_factory=set)
    # Plain sentences for the case page about money we can't ask for.
    blocked: list[str] = field(default_factory=list)
    # When a temporary freeze must be renewed. The case has to look again at that moment, not a little later.
    renew_at: datetime | None = None


def plan_account(
    holding: Holding,
    account: AccountRecord,
    rules: BankRules,
    proof: Proof,
    actions: list[Action],
    freezes: list[Freeze],
    now: datetime,
) -> MoneyPlan:
    """What to do next about the stolen money in one account."""
    plan = MoneyPlan()
    mine = [freeze for freeze in freezes if freeze.account_id == account.id]
    for freeze in mine:
        _look_after(freeze, rules, proof, holding, actions, now, plan)
    requests = [
        action
        for action in actions
        if action.type == "REQUEST_FREEZE"
        and action.request["account_id"] == account.id
        and not action.purpose.startswith("renew")
    ]
    pending = sum(a.request["amount"] for a in requests if a.status in _UNFINISHED)
    # Money that we gave back was not stolen, so it is never frozen a second time.
    settled = sum(f.amount for f in mine if f.status in ("STARTING", "ACTIVE", "UNDER_REVIEW", "RELEASED"))
    amount = holding.remaining - settled - pending
    if account.available is not None:
        # The bank can only freeze what is there and not frozen yet, also by someone else.
        amount = min(amount, account.available - pending)
    else:
        amount = _less_after_refusals(amount, holding.small_spending, _refusals(requests, "INSUFFICIENT_BALANCE"))
    if amount < SMALL_PAYMENT or len(requests) >= _MAX_REQUESTS_PER_ACCOUNT:
        return plan
    _request_freeze(holding, account, rules, proof, actions, requests, amount, now, plan)
    return plan


def plan_release(
    freeze_id: str,
    account_id: str,
    amount: int,
    rules: BankRules,
    proof: dict[Evidence, tuple[str, ...]],
    tries: list[Action],
    why: str,
) -> Planned | None:
    """Give money back. The second try sends all the proof we have, and then we stop asking."""
    if len(tries) >= 2:
        return None
    needed = set(proof) if tries else rules.release_needs
    evidence = tuple(ref for kind, refs in proof.items() if kind in needed for ref in refs)
    return Planned(
        purpose=f"release {freeze_id} #{len(tries) + 1}",
        request={"type": "RELEASE_FREEZE", "freeze_id": freeze_id, "reason": why, "evidence": list(evidence)},
        bank=rules.bank_id,
        title=f"Asked {rules.bank_id} to release {taka(amount)} in {account_id}",
        detail=why,
        evidence=evidence,
        documents=(*rules.release_documents, "CN-02", "CN-03"),
    )


def _request_freeze(
    holding: Holding,
    account: AccountRecord,
    rules: BankRules,
    proof: Proof,
    actions: list[Action],
    requests: list[Action],
    amount: int,
    now: datetime,
    plan: MoneyPlan,
) -> None:
    trace_ids = tuple(hop.payment.ref for hop in holding.arrivals)
    approval = _approval(actions, account.id, amount)
    evidence_by_kind = {
        Evidence.TRACE: trace_ids,
        Evidence.ACCOUNT_CHECK: (account.id,),
        Evidence.STATEMENT: proof.statement,
        Evidence.POLICE_REPORT: proof.police_report,
        Evidence.APPROVAL: approval,
    }
    have = {kind for kind, ids in evidence_by_kind.items() if ids}
    # Under a document that the bank read more strictly than we did, only the report can help.
    wants_report = {a.request["basis"] for a in requests if _refused_for(a, "POLICE_REPORT_REQUIRED")}
    choice = rules.choose_freeze(amount, have, wants_report)
    if choice is None:
        plan.blocked.append(f"{account.bank} has no rule that lets us freeze {taka(amount)} in {account.id}.")
        return
    refused = [a for a in requests if (a.result or {}).get("status") == "REJECTED"]
    if choice.rule.one_request_per_account and any(a.status in _UNFINISHED or a.result for a in requests):
        reason = (refused[-1].result or {}).get("reason") if refused else "one was accepted before"
        plan.blocked.append(f"{account.bank} takes one freeze request per account in a case ({reason}).")
        return
    if wants_report and not proof.police_report:
        plan.missing.add(Evidence.POLICE_REPORT)
    if choice.missing:
        _get_missing(choice.missing, choice.basis, account.id, account.bank, amount, trace_ids, actions, plan)
        return
    limit = choice.rule.max_per_request
    part = min(amount, limit) if limit else amount
    # A bank knows its rules better than we do. After such a refusal we send all the proof we have, or ask for less.
    wants_more = _refusals(requests, "EVIDENCE_MISSING") + _refusals(requests, "POLICE_REPORT_REQUIRED")
    needed = have if wants_more else choice.rule.proof_for(part)
    part //= 2 ** _refusals(requests, "OVER_LIMIT")
    evidence = [ref for kind in Evidence if kind in needed for ref in evidence_by_kind[kind]]
    channel = rules.channel(now)
    if refused and refused[-1].result.get("reason") == "WRONG_CHANNEL":
        # The bank knows its own desk hours better than we do.
        channel = None if "channel" in refused[-1].request else "NIGHT"
    request = _freeze_request(account.id, part, choice.basis, evidence, channel)
    if same := next((a for a in refused if a.request == request), None):
        plan.blocked.append(f"{account.bank} refused this same request ({same.result.get('reason')}).")
        return
    temporary = f" for {choice.rule.lasts_minutes} minutes" if choice.rule.is_temporary else ""
    plan.actions.append(
        Planned(
            purpose=f"freeze {account.id} #{len(requests) + 1}",
            request=request,
            bank=account.bank,
            title=f"Asked {account.bank} to freeze {taka(part)} in {account.id}{temporary}",
            detail=_why_this_amount(holding, account, part, amount, channel),
            evidence=tuple(evidence),
            documents=(choice.basis,),
        )
    )


def _refused_for(action: Action, reason: str) -> bool:
    return (action.result or {}).get("reason") == reason


def _refusals(requests: list[Action], reason: str) -> int:
    return sum(_refused_for(request, reason) for request in requests)


def _less_after_refusals(amount: int, small_spending: int, refusals: int) -> int:
    """Some banks don't show balances, and say only that there is less than we asked for. First we take off the
    everyday payments that we saw, and then we ask for half."""
    if refusals and small_spending:
        amount, refusals = amount - small_spending, refusals - 1
    return amount // 2**refusals


def _get_missing(
    missing: set[Evidence],
    basis: str,
    account_id: str,
    bank: str,
    amount: int,
    trace_ids: tuple[str, ...],
    actions: list[Action],
    plan: MoneyPlan,
) -> None:
    """Ask for an approval ourselves. All other proof comes from the caller, whom the case loop asks."""
    plan.missing |= missing - {Evidence.APPROVAL}
    if Evidence.APPROVAL not in missing:
        return
    if _approval_refused(actions, account_id):
        plan.blocked.append(f"The approval to freeze {taka(amount)} in {account_id} was refused.")
        return
    plan.actions.append(
        Planned(
            purpose=f"escalate {account_id} {amount}",
            request={"type": "ESCALATE", "account_id": account_id, "amount": amount, "evidence": list(trace_ids)},
            bank=bank,
            title=f"Asked for approval to freeze {taka(amount)} in {account_id}",
            detail=f"{basis} needs an approval for an amount of this size.",
            evidence=trace_ids,
            documents=(basis,),
        )
    )


def _freeze_request(account_id: str, amount: int, basis: str, evidence: list[str], channel: str | None) -> dict:
    request = {
        "type": "REQUEST_FREEZE",
        "account_id": account_id,
        "amount": amount,
        "basis": basis,
        "evidence": evidence,
    }
    return request | ({"channel": channel} if channel else {})


def _why_this_amount(holding: Holding, account: AccountRecord, part: int, amount: int, channel: str | None) -> str:
    text = f"{taka(holding.arrived)} of the stolen money reached this account"
    text += f" and {taka(holding.moved_on)} has moved on." if holding.moved_on else "."
    if part < amount:
        text += f" The bank allows at most {taka(part)} in one request, so the rest follows separately."
    elif account.available is not None and amount < holding.remaining:
        text += " We ask only for what is still there and not frozen yet."
    return text + (" Sent through the bank's night channel." if channel else "")


def _look_after(
    freeze: Freeze,
    rules: BankRules,
    proof: Proof,
    holding: Holding,
    actions: list[Action],
    now: datetime,
    plan: MoneyPlan,
) -> None:
    """Confirm a freeze that isn't permanent yet, or renew it while the proof is on its way."""
    under_review = freeze.status == "UNDER_REVIEW"
    if freeze.status not in ("ACTIVE", "STARTING", "UNDER_REVIEW") or (freeze.kind == "PERMANENT" and not under_review):
        return
    confirms = [a for a in actions if a.type == "CONFIRM_FREEZE" and a.request["freeze_id"] == freeze.freeze_id]
    # A bank that confirms a freeze first would take a renewal that arrives later for a second freeze.
    renewals = [a for a in actions if a.purpose.startswith(f"renew {freeze.freeze_id} ")]
    if any(a.status in _UNFINISHED for a in confirms + renewals):
        return
    current = rules.rule_behind(freeze.basis)
    if current is None and (choice := rules.choose_freeze(freeze.amount, set(Evidence))):
        current = choice.basis, choice.rule
    if current is None:
        plan.blocked.append(f"No current rule of {freeze.bank} lets us keep freeze {freeze.freeze_id}.")
        return
    basis, rule = current
    evidence_by_kind = {
        Evidence.TRACE: tuple(hop.payment.ref for hop in holding.arrivals),
        Evidence.ACCOUNT_CHECK: (freeze.account_id,),
        Evidence.STATEMENT: proof.statement,
        Evidence.POLICE_REPORT: proof.police_report,
        Evidence.APPROVAL: _approval(actions, freeze.account_id, freeze.amount),
    }
    have = {kind for kind, ids in evidence_by_kind.items() if ids}
    needed = rule.proof_to_confirm(freeze.amount) if rule.is_temporary else rule.proof_for(freeze.amount)
    # As with a request, a bank that wants more than we read in its document gets all the proof we have.
    tried = [a for a in confirms if a.request["basis"] == basis]
    if _refusals(tried, "POLICE_REPORT_REQUIRED"):
        needed = needed | have | {Evidence.POLICE_REPORT}
    elif _refusals(tried, "EVIDENCE_MISSING"):
        needed = needed | have
    missing = needed - have
    evidence = [ref for kind in Evidence if kind in needed for ref in evidence_by_kind[kind]]
    if not missing and not any(a.request["evidence"] == evidence for a in tried):
        what = f"{taka(freeze.amount)} freeze on {freeze.account_id}"
        title = f"Asked {freeze.bank} to confirm the {what} under {basis}"
        why = "The rule behind this freeze was replaced, so the bank wants it confirmed under the new one."
        if not under_review:
            title, why = f"Asked {freeze.bank} to make the {what} permanent", "All the proof has arrived."
        plan.actions.append(
            Planned(
                purpose=f"confirm {freeze.freeze_id} #{len(confirms) + 1}",
                request={
                    "type": "CONFIRM_FREEZE",
                    "freeze_id": freeze.freeze_id,
                    "basis": basis,
                    "evidence": evidence,
                },
                bank=freeze.bank,
                title=title,
                detail=why,
                evidence=tuple(evidence),
                documents=(basis,),
            )
        )
        return
    trace_ids = evidence_by_kind[Evidence.TRACE]
    _get_missing(missing, basis, freeze.account_id, freeze.bank, freeze.amount, trace_ids, actions, plan)
    # A freeze without an end has nothing to renew, also when a new rule gives an end to the next ones.
    first_proof = rule.proof_for(freeze.amount)
    if rule.renewable and freeze.ends_at is not None and first_proof <= have:
        renew_at = _time_to_renew(freeze, rule, actions)
        if now >= renew_at:
            evidence = [ref for kind in Evidence if kind in first_proof for ref in evidence_by_kind[kind]]
            plan.actions.append(_renewal(freeze, basis, evidence, rules.channel(now)))
        else:
            plan.renew_at = renew_at


def _time_to_renew(freeze: Freeze, rule: FreezeRule, actions: list[Action]) -> datetime:
    """After a third of the promised time: a renewal takes minutes, and a bank may end a freeze sooner than its
    document says."""
    accepted = [
        a.finished_at
        for a in actions
        if a.type == "REQUEST_FREEZE" and (a.result or {}).get("freeze_id") == freeze.freeze_id
    ]
    return max(accepted, default=freeze.placed_at) + timedelta(minutes=rule.lasts_minutes) / 3


def _renewal(freeze: Freeze, basis: str, evidence: list[str], channel: str | None) -> Planned:
    """`basis` is the document that counts now, which may have replaced the one that the freeze began under."""
    request = _freeze_request(freeze.account_id, freeze.amount, basis, evidence, channel)
    return Planned(
        # The end time makes each renewal a new purpose, and keeps one renewal from being sent twice.
        purpose=f"renew {freeze.freeze_id} {freeze.ends_at:%H:%M}",
        request=request,
        bank=freeze.bank,
        title=f"Asked {freeze.bank} to renew the temporary freeze on {freeze.account_id}",
        detail=f"It ends at {freeze.ends_at:%H:%M}, and the proof to make it permanent hasn't arrived.",
        evidence=tuple(evidence),
        documents=(basis,),
    )


def _approval_refused(actions: list[Action], account_id: str) -> bool:
    return any(
        a.type == "ESCALATE" and a.request["account_id"] == account_id and (a.result or {}).get("status") == "REFUSED"
        for a in actions
    )


def _approval(actions: list[Action], account_id: str, amount: int) -> tuple[str, ...]:
    return tuple(
        a.result["evidence_id"]
        for a in actions
        if a.type == "ESCALATE"
        and (a.result or {}).get("status") == "APPROVED"
        and a.request["account_id"] == account_id
        and a.request["amount"] >= amount
    )[-1:]
