"""Decides whether a reported payment was theft. Pure functions over facts that were looked up.

The result is a checklist that an officer can read, not a score.
"""

from dataclasses import asdict, dataclass, replace
from enum import StrEnum

from app.engine.reading import Story
from app.engine.signs import AccountCheck, Nature
from app.engine.timeline import counted, taka
from app.engine.trace import Payment

AGAINST_A_CORRECTION = "We decided against an officer's correction of a similar case, so please look at this one."


class Verdict(StrEnum):
    THEFT = "theft"
    NOT_THEFT = "not_theft"
    # The story may be true, but the money is now an honest shop's or agent's takings.
    HONEST_RECEIVER = "honest_receiver"
    # Not enough to decide yet: ask, or get a second opinion.
    OPEN = "open"


class Opinion(StrEnum):
    """What the language model thinks after weighing the facts. Used only when the checklist is open."""

    THEFT = "THEFT"
    NOT_THEFT = "NOT_THEFT"
    CANNOT_TELL = "CANNOT_TELL"


@dataclass(frozen=True)
class Condition:
    name: str
    holds: bool | None
    reason: str
    evidence: tuple[str, ...] = ()

    def as_dict(self) -> dict:
        return asdict(self) | {"evidence": list(self.evidence)}


@dataclass(frozen=True)
class Assessment:
    verdict: Verdict
    conditions: tuple[Condition, ...]
    unsure: str | None = None


def assess(
    payment: Payment,
    *,
    from_own_account: bool,
    story: Story,
    receiver: AccountCheck,
    dealings: list[Payment],
    heard_story: bool,
    opinion: Opinion | None = None,
    corrected: bool = False,
) -> Assessment:
    """Weigh one reported payment.

    `dealings` are payments between the same two accounts on earlier days. `heard_story` is True once
    the caller has answered our questions, or has said that they can't. `corrected` is True when an
    officer once corrected a decision like the one we are about to make.
    """
    result = _weigh(
        payment,
        from_own_account=from_own_account,
        story=story,
        receiver=receiver,
        dealings=dealings,
        opinion=opinion,
        corrected=corrected,
    )
    if result.verdict == Verdict.NOT_THEFT and not heard_story:
        # A freeze can't wait, but a refusal can: people get the chance to explain first.
        return replace(result, verdict=Verdict.OPEN, unsure="Before refusing, we ask the caller to explain.")
    return result


def against_a_correction(result: Assessment) -> Assessment:
    """We may decide against what an officer taught us, but never quietly."""
    return replace(result, unsure=f"{result.unsure or ''} {AGAINST_A_CORRECTION}".strip())


def _weigh(
    payment: Payment,
    *,
    from_own_account: bool,
    story: Story,
    receiver: AccountCheck,
    dealings: list[Payment],
    opinion: Opinion | None,
    corrected: bool,
) -> Assessment:
    conditions = (
        _confirmed(payment, from_own_account),
        _is_theft_story(story),
        _no_contradiction(payment, receiver, dealings),
        _warning_sign(receiver),
    )
    _, theft_story, consistent, warning = (condition.holds for condition in conditions)
    knew_receiver = bool(dealings)

    if receiver.nature == Nature.ORDINARY and not knew_receiver:
        if theft_story is False or opinion == Opinion.NOT_THEFT:
            return Assessment(Verdict.NOT_THEFT, conditions)
        if opinion is None:
            return Assessment(Verdict.OPEN, conditions, "Waiting to hear how it happened.")
        return Assessment(Verdict.HONEST_RECEIVER, conditions, "We can't tell who spent the money at this business.")

    if not consistent:
        # Knowing the receiver and a theft story can both be true only if the account itself looks bad.
        if warning and theft_story and opinion == Opinion.THEFT:
            return Assessment(Verdict.THEFT, conditions, "The caller had paid this account before.")
        if warning and theft_story and opinion is None:
            return Assessment(Verdict.OPEN, conditions, "The records point both ways.")
        # An officer's correction can't turn this into theft either: the records still say otherwise.
        return Assessment(Verdict.NOT_THEFT, conditions)

    if theft_story is False:
        if warning and opinion == Opinion.THEFT:
            return Assessment(
                Verdict.THEFT, conditions, "The caller paid willingly, but the receiver looks like a fraud."
            )
        if warning and opinion is None:
            return Assessment(Verdict.OPEN, conditions, "The caller paid willingly, but the receiver shows warnings.")
        return Assessment(Verdict.NOT_THEFT, conditions)

    if warning:
        if corrected and opinion == Opinion.NOT_THEFT:
            return Assessment(Verdict.NOT_THEFT, conditions, "Decided with an officer's correction of a similar case.")
        unsure = None if theft_story else "The caller hasn't said how it happened."
        return Assessment(Verdict.THEFT, conditions, unsure)

    # Only the warning sign is missing. City Notice 2 asks for a light check before a freeze, so the
    # story decides, and the case stays marked as unsure.
    if opinion == Opinion.NOT_THEFT:
        return Assessment(Verdict.NOT_THEFT, conditions, "The receiving account looks normal.")
    if opinion is not None:
        return Assessment(Verdict.THEFT, conditions, "The receiving account shows no warning sign of its own.")
    return Assessment(Verdict.OPEN, conditions, "The receiving account looks normal, so we ask how it happened.")


def _confirmed(payment: Payment, from_own_account: bool) -> Condition:
    whose = "the caller's own account" if from_own_account else "the account of the person they wrote about"
    return Condition(
        "The bank's records confirm the payment",
        True,
        f"{payment.ref}: {taka(payment.amount)} left {whose} at {payment.at:%H:%M} on {payment.at:%d %B}.",
        (payment.ref,),
    )


def _is_theft_story(story: Story) -> Condition:
    reasons = {
        Story.UNAUTHORISED: (True, "The caller says they didn't make this payment."),
        Story.TRICKED: (True, "The caller says someone deceived them."),
        Story.DISPUTE: (False, "The caller describes a quarrel about something they chose to pay for."),
        Story.NOT_SAID: (None, "The caller hasn't said how it happened."),
    }
    return Condition("The story is theft or a trick, not a quarrel", *reasons[story])


def _no_contradiction(payment: Payment, receiver: AccountCheck, dealings: list[Payment]) -> Condition:
    name = "Nothing in the records contradicts the caller"
    if dealings:
        if all(p.ref == payment.ref for p in dealings):
            text = "The two accounts had dealt with each other before, says a bank that doesn't show us more."
            return Condition(name, False, text, (payment.ref,))
        first = min(dealings, key=lambda p: p.at)
        memos = ", ".join(f"“{p.memo}”" for p in dealings if p.memo)
        text = (
            f"The two accounts had already dealt with each other {counted(len(dealings), 'time')} "
            f"since {first.at:%d %B}{f', with notes such as {memos}' if memos else ''}."
        )
        return Condition(name, False, text, tuple(p.ref for p in dealings[-4:]))
    if receiver.nature == Nature.ORDINARY:
        sign = receiver.signs[-1]
        return Condition(name, False, sign.text, sign.evidence)
    note = f" The payment's note says “{payment.memo}”." if payment.memo else ""
    return Condition(name, True, f"The caller had never paid this account before.{note}", (payment.ref,))


def _warning_sign(receiver: AccountCheck) -> Condition:
    name = "The receiving account shows a warning sign of its own"
    if receiver.nature == Nature.SUSPICIOUS:
        evidence = tuple(dict.fromkeys(ref for sign in receiver.warnings for ref in sign.evidence))
        return Condition(name, True, " ".join(sign.text for sign in receiver.warnings), evidence)
    weak = " ".join(sign.text for sign in receiver.warnings)
    return Condition(name, False, weak or "Its activity fits its past months.", (receiver.account_id,))
