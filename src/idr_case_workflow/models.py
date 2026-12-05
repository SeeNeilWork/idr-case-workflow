"""Plain dataclasses for the synthetic dataset, plus an injectable clock.

Library code never reads the real date. Every function that needs "today"
takes an ``as_of`` date or a ``Clock``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Protocol


class Clock(Protocol):
    def today(self) -> date: ...


@dataclass(frozen=True)
class FixedClock:
    day: date

    def today(self) -> date:
        return self.day


@dataclass(frozen=True)
class Provider:
    name: str
    npi: str
    tin: str
    specialty: str


@dataclass(frozen=True)
class Payer:
    payer_id: str
    name: str
    plan_type: str  # fully_insured, self_funded, medicare_advantage, medicaid_managed_care, ...
    tpa: str | None = None  # third-party administrator for self-funded plans
    opted_into_state_law: tuple[str, ...] = ()  # self-funded plans that opted in, by state


@dataclass(frozen=True)
class State:
    code: str
    name: str
    # Plan types for which a specified state law sets the payment amount.
    specified_state_law_plan_types: tuple[str, ...] = ()


@dataclass(frozen=True)
class EvidenceItem:
    factor: str
    text: str


@dataclass(frozen=True)
class Extension:
    """A government-granted extension (extenuating circumstances). Not for payment."""

    applies_to: str  # "notice", "initiation" or "offers"
    new_deadline: date
    reason: str


@dataclass(frozen=True)
class Determination:
    determination_date: date
    batched: bool
    prevailing_party: str  # "provider" or "payer"
    provider_offer: Decimal
    payer_offer: Decimal
    post_decision_payment_date: date | None = None

    @property
    def selected_amount(self) -> Decimal:
        return self.provider_offer if self.prevailing_party == "provider" else self.payer_offer


@dataclass(frozen=True)
class Claim:
    case_id: str
    claim_id: str
    patient_id: str
    encounter_id: str
    payer_id: str
    plan_id: str
    state: str
    service_type: str
    service_code: str
    date_of_service: date
    billed: Decimal
    paid: Decimal
    patient_cost_share: Decimal
    qpa: Decimal | None
    remit_received_date: date | None
    provider_npi: str = "9999000001"
    provider_tin: str = "99-0000001"
    modifiers: tuple[str, ...] = ()
    add_on_codes: tuple[str, ...] = ()
    bundled_arrangement: bool = False
    consent_waiver_signed: bool = False
    notice_sent_date: date | None = None
    settled_date: date | None = None
    settled_amount: Decimal | None = None
    initiated_date: date | None = None
    initiated_by: str = "provider"
    filed_as_batch: bool = False
    offer_submitted_date: date | None = None
    determination: Determination | None = None
    duplicate_of: str | None = None
    extension: Extension | None = None
    evidence: tuple[EvidenceItem, ...] = ()

    @property
    def line_items(self) -> int:
        """Line items that count toward the 50-item batch cap (add-ons do not)."""
        return 1


@dataclass(frozen=True)
class Dataset:
    provider: Provider
    payers: dict[str, Payer]
    states: dict[str, State]
    claims: tuple[Claim, ...]
    meta: dict[str, str] = field(default_factory=dict)

    def claim(self, case_id: str) -> Claim:
        for claim in self.claims:
            if claim.case_id == case_id:
                return claim
        raise KeyError(f"unknown case id {case_id!r}")
