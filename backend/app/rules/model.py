"""The shape of a bank's fraud rules, and how to choose the one that applies."""

from collections.abc import Collection, Iterable
from datetime import date, datetime, time
from enum import StrEnum

from pydantic import BaseModel, Field


class Evidence(StrEnum):
    """Kinds of proof a bank can ask for. Each one maps to ids the City API accepts."""

    TRACE = "trace"
    ACCOUNT_CHECK = "account_check"
    STATEMENT = "statement"
    POLICE_REPORT = "police_report"
    APPROVAL = "approval"


class Requirement(BaseModel):
    evidence: Evidence
    above: int | None = Field(None, description="Only needed for amounts above this many Taka. Null: always needed.")

    def applies_to(self, amount: int) -> bool:
        return self.above is None or amount > self.above


class FreezeRule(BaseModel):
    lasts_minutes: int | None = Field(None, description="For a temporary freeze. Null when it is permanent at once.")
    needs: list[Requirement]
    confirm_needs: list[Requirement] = Field([], description="Proof needed to make a temporary freeze permanent.")
    max_total: int | None = Field(None, description="The rule can't be used at all above this amount.")
    max_per_request: int | None = Field(None, description="Larger amounts must go in several requests.")
    one_request_per_account: bool = Field(False, description="A second request on the same account is refused.")
    renewable: bool = Field(False, description="Asking again extends a temporary freeze.")

    @property
    def is_temporary(self) -> bool:
        return self.lasts_minutes is not None

    def proof_for(self, amount: int) -> set[Evidence]:
        return {need.evidence for need in self.needs if need.applies_to(amount)}

    def proof_to_confirm(self, amount: int) -> set[Evidence]:
        return {need.evidence for need in self.confirm_needs if need.applies_to(amount)}


class NightDesk(BaseModel):
    """Hours in which requests must carry `channel: NIGHT`."""

    starts: time
    ends: time

    def is_open(self, moment: datetime) -> bool:
        now = moment.time().replace(tzinfo=None)
        if self.starts <= self.ends:
            return self.starts <= now < self.ends
        return now >= self.starts or now < self.ends


class ActivityRange(BaseModel):
    """What the bank calls ordinary for one type of account. A guide, never proof."""

    account_type: str
    monthly_received: int
    largest_payment: int | None = None
    until: date | None = None
    paid_on_to: list[str] = Field(
        [], description="It counts only if the money goes on to somebody whose name has one of these words."
    )


class RuleDocument(BaseModel):
    """One bank document that says something about freezing, releasing or judging an account."""

    id: str
    issuer: str
    title: str
    is_circular: bool
    effective: date
    replaces: str | None = None
    overrides_freeze_rule_of: str | None = Field(
        None, description="A document whose freezing section this one takes over, while its other sections still apply."
    )
    freeze: FreezeRule | None = None
    release_needs: list[Evidence] | None = None
    night_desk: NightDesk | None = None
    ordinary_activity: list[ActivityRange] = []


class FreezeChoice(BaseModel):
    basis: str
    rule: FreezeRule
    missing: set[Evidence]


class BankRules(BaseModel):
    """The rules of one bank that are in force at one moment."""

    bank_id: str
    documents: list[RuleDocument]

    def choose_freeze(
        self, amount: int, have: set[Evidence], wants_report: Collection[str] = ()
    ) -> FreezeChoice | None:
        """Prefer a rule whose proof is complete, and among those a permanent freeze.

        When proof is missing, a rule that waits for a police report comes last: that takes the caller the longest.
        `wants_report` names documents under which the bank has asked for such a report, whatever we read in them.
        """
        choices = [
            FreezeChoice(
                basis=doc.id,
                rule=doc.freeze,
                missing=(doc.freeze.proof_for(amount) | ({Evidence.POLICE_REPORT} if doc.id in wants_report else set()))
                - have,
            )
            for doc in self.documents
            if doc.freeze and (doc.freeze.max_total is None or amount <= doc.freeze.max_total)
        ]
        return min(
            choices,
            key=lambda c: (len(c.missing), Evidence.POLICE_REPORT in c.missing, c.rule.is_temporary),
            default=None,
        )

    def freeze_rule(self, basis: str) -> FreezeRule | None:
        return next((doc.freeze for doc in self.documents if doc.id == basis), None)

    def rule_behind(self, basis: str) -> tuple[str, FreezeRule] | None:
        """The rule that a freeze was placed under, or the one that has replaced it since."""
        rules = [(doc.id, doc.freeze) for doc in self.documents if doc.freeze and basis in (doc.id, doc.replaces)]
        return rules[0] if rules else None

    def everything_it_may_ask(self, amount: int) -> set[Evidence]:
        """All proof any of this bank's freeze rules could need, so we can collect it in advance."""
        rules = [doc.freeze for doc in self.documents if doc.freeze]
        return set().union(*(rule.proof_for(amount) | rule.proof_to_confirm(amount) for rule in rules))

    @property
    def release_needs(self) -> set[Evidence]:
        """Two items of evidence, or the strictest usual pair when a bank's documents don't say."""
        for doc in self.documents:
            if doc.release_needs is not None:
                return set(doc.release_needs)
        return {Evidence.ACCOUNT_CHECK, Evidence.STATEMENT, Evidence.TRACE}

    @property
    def release_documents(self) -> list[str]:
        """The bank's own document about releases, if it has one."""
        return [doc.id for doc in self.documents if doc.release_needs is not None][:1]

    def ordinary_ranges(self, account_type: str, on: date) -> list[ActivityRange]:
        """What the bank calls usual for such an account. Circulars come first."""
        return [
            entry
            for doc in self.documents
            for entry in doc.ordinary_activity
            if entry.account_type.upper() == account_type.upper() and (entry.until is None or on <= entry.until)
        ]

    def channel(self, moment: datetime) -> str | None:
        desks = [doc.night_desk for doc in self.documents if doc.night_desk]
        return "NIGHT" if any(desk.is_open(moment) for desk in desks) else None


class RuleBook(BaseModel):
    """All fraud rules. City Notice 1 decides which of them count."""

    documents: list[RuleDocument]

    def for_bank(self, bank_id: str, on: date) -> BankRules:
        """Only the bank's own documents, in force on that day: circulars first, then the newest."""
        in_force = [doc for doc in self.documents if doc.issuer == bank_id and doc.effective <= on]
        replaced = {doc.replaces for doc in in_force}
        taken_over = {doc.overrides_freeze_rule_of for doc in in_force}
        kept = [
            doc.model_copy(update={"freeze": None}) if doc.id in taken_over else doc
            for doc in in_force
            if doc.id not in replaced
        ]
        kept.sort(key=lambda doc: (doc.is_circular, doc.effective), reverse=True)
        return BankRules(bank_id=bank_id, documents=kept)

    def with_change(self, withdrawn: str, new: RuleDocument) -> "RuleBook":
        """A copy for one run: the base book never changes."""
        kept = [doc for doc in self.documents if doc.id not in (withdrawn, new.id)]
        return RuleBook(documents=[*kept, new])


def issuers_with_authority(documents: Iterable[dict], banks: set[str]) -> list[dict]:
    """City Notice 1, section 1: only the five banks and the City Banking Office issue rules."""
    return [doc for doc in documents if doc["issuer"] in banks | {"CITY"}]
