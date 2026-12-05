"""The active rules profile.

Every number and assumption the engine uses lives here, in one frozen
dataclass. Nothing elsewhere in the package hard-codes a deadline length,
a fee or a date cutoff. To model a rule change, build a new profile with
``dataclasses.replace(DEFAULT_RULES, ...)``.

The default profile reflects the federal No Surprises Act IDR process as
researched on 2026-12-04. It is simplified and is not legal advice.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from types import MappingProxyType

SOURCES: tuple[str, ...] = (
    "https://www.ecfr.gov/current/title-45/section-149.510",
    "https://www.ecfr.gov/current/title-45/section-149.140",
    "https://www.federalregister.gov/documents/2026/06/04/2026-11140/"
    "federal-independent-dispute-resolution-operations",
    "https://www.cms.gov/newsroom/fact-sheets/"
    "federal-independent-dispute-resolution-operations-final-rule",
    "https://www.cms.gov/sites/default/files/2026-10/idr-batching-bundling-guidance.pdf",
    "https://www.cms.gov/initiatives/no-surprise-billing/overview/notices",
)

UNCERTAINTIES: tuple[str, ...] = (
    "The 2026 operations rule is phased in through 2027. Parts of it (open negotiation "
    "notice and response, initiation, entity selection, offer deadlines) apply only after "
    "the government announces portal functionality plus 90 days. Check the CMS notices page.",
    "It is not settled whether the offer and decision clocks run from joint selection or "
    "from final selection of the IDR entity (switch: selection_anchor).",
    "Weekend-holiday observance and whether the start day counts as day 1 are assumptions "
    "(switches: observe_weekend_holidays, day_one_counts_start).",
    "Each IDR entity sets its own fee inside a government range, and the ranges change by "
    "year. The assumed fee is the midpoint of the range.",
    "The QPA is calculated by the payer. This tool never recomputes it.",
    "The QPA is a required consideration, not a presumption (the 2022 court rulings in "
    "Texas Medical Association v. HHS and LifeNet v. HHS removed the presumption standard).",
)

# Anesthesia Category I CPT ranges (primary codes, not add-ons), used for the
# "same CPT code range" batching criterion.
ANESTHESIA_RANGES: tuple[tuple[str, str], ...] = (
    ("00100", "00222"),
    ("00300", "00352"),
    ("00400", "00474"),
    ("00500", "00580"),
    ("00600", "00670"),
    ("00700", "00797"),
    ("00800", "00882"),
    ("00902", "00952"),
    ("01112", "01173"),
    ("01200", "01274"),
    ("01320", "01444"),
    ("01462", "01522"),
    ("01610", "01680"),
    ("01710", "01782"),
    ("01810", "01860"),
    ("01916", "01942"),
    ("01951", "01953"),
    ("01958", "01969"),
    ("01990", "01999"),
)


def _ro(mapping: dict) -> Mapping:
    return MappingProxyType(mapping)


@dataclass(frozen=True)
class FeeRange:
    low: Decimal
    high: Decimal

    @property
    def midpoint(self) -> Decimal:
        return ((self.low + self.high) / 2).quantize(Decimal("0.01"))


@dataclass(frozen=True)
class FeeSchedule:
    """Fee table. Labeled 'as of Dec 2026, changes by year'."""

    label: str = "as of Dec 2026, changes by year"
    # (effective_from, administrative fee per party per dispute)
    admin_fee_table: tuple[tuple[date, Decimal], ...] = (
        (date(2022, 1, 1), Decimal("115.00")),
        (date(2026, 6, 11), Decimal("15.00")),
    )
    single_entity_fee: FeeRange = FeeRange(Decimal("200"), Decimal("840"))
    batched_entity_fee: FeeRange = FeeRange(Decimal("268"), Decimal("1173"))
    # Added for each additional block of 25 line items, beginning with the 26th.
    batched_per_25_fee: FeeRange = FeeRange(Decimal("75"), Decimal("250"))
    # Entities charge a fixed fee inside the range; we assume the midpoint.
    assumed_single_entity_fee: Decimal = FeeRange(Decimal("200"), Decimal("840")).midpoint
    assumed_batched_entity_fee: Decimal = FeeRange(Decimal("268"), Decimal("1173")).midpoint
    assumed_batched_per_25_fee: Decimal = FeeRange(Decimal("75"), Decimal("250")).midpoint

    def admin_fee(self, initiation_date: date) -> Decimal:
        fee = self.admin_fee_table[0][1]
        for effective_from, amount in self.admin_fee_table:
            if initiation_date >= effective_from:
                fee = amount
        return fee


@dataclass(frozen=True)
class RulesProfile:
    name: str = "federal-default"
    researched_on: date = date(2026, 12, 4)
    sources: tuple[str, ...] = SOURCES
    uncertainties: tuple[str, ...] = UNCERTAINTIES

    # Business-day calendar assumptions
    observe_weekend_holidays: bool = True
    day_one_counts_start: bool = True

    # Clocks (BD = business days, CD = calendar days)
    notice_window_bd: int = 30
    negotiation_period_bd: int = 30
    initiation_window_bd: int = 4
    entity_selection_bd: int = 3
    conflict_review_extra_bd: int = 0
    selection_anchor: str = "joint"  # "joint" or "final"
    offer_bd: int = 10
    decision_bd: int = 30
    eligibility_call_bd: int = 5  # informational only
    payment_cd: int = 30

    # Cooling-off
    cooling_off_single_cd: int = 90
    cooling_off_single_resubmit_bd: int = 30
    cooling_off_batched_bd: int = 30
    cooling_off_batched_resubmit_bd: int = 4
    batched_cooling_rule_start: date = date(2026, 11, 1)

    # Batching
    batching_rule_start: date = date(2026, 11, 1)
    batch_max_line_items: int = 50
    batch_furnish_period_bd: int = 30
    add_on_codes: frozenset[str] = frozenset({"99140", "99135", "99116", "99100"})
    anesthesia_ranges: tuple[tuple[str, str], ...] = ANESTHESIA_RANGES

    # Eligibility
    min_service_date: date = date(2022, 1, 1)
    covered_service_types: Mapping[str, str] = field(
        default_factory=lambda: _ro(
            {
                "emergency": "emergency service",
                "nonemergency_innetwork_facility": (
                    "non-emergency service by an out-of-network provider at an in-network facility"
                ),
                "air_ambulance": "air ambulance service",
            }
        )
    )
    # Simplified table of plan types the federal IDR process does not reach.
    excluded_plan_types: Mapping[str, str] = field(
        default_factory=lambda: _ro(
            {
                "medicare_advantage": "Medicare or Medicare Advantage",
                "medicaid_managed_care": "Medicaid or CHIP managed care",
                "tricare_va_ihs": "TRICARE, VA or IHS coverage",
                "excepted_or_short_term": "excepted-benefit or short-term style coverage",
            }
        )
    )
    # Service types where notice-and-consent is generally not allowed.
    no_consent_service_types: frozenset[str] = frozenset({"emergency", "air_ambulance"})

    # Deadline engine
    at_risk_bd: int = 3
    new_intake_bd: int = 5

    # Fees
    fees: FeeSchedule = FeeSchedule()

    # Offer builder. ILLUSTRATIVE ONLY: these numbers are placeholders for a
    # learning tool, not a pricing recommendation.
    target_qpa_multiple_default: Decimal = Decimal("1.50")
    target_qpa_multiple_by_payer: Mapping[str, Decimal] = field(default_factory=lambda: _ro({}))
    target_qpa_multiple_by_code: Mapping[str, Decimal] = field(default_factory=lambda: _ro({}))
    assumed_payer_offer_qpa_multiple: Decimal = Decimal("1.00")
    assumed_win_probability: Decimal = Decimal("0.50")

    def __post_init__(self) -> None:
        if self.selection_anchor not in ("joint", "final"):
            raise ValueError("selection_anchor must be 'joint' or 'final'")
        if not Decimal("0") <= self.assumed_win_probability <= Decimal("1"):
            raise ValueError("assumed_win_probability must be between 0 and 1")

    def target_multiple(self, payer_id: str, service_code: str) -> Decimal:
        if service_code in self.target_qpa_multiple_by_code:
            return self.target_qpa_multiple_by_code[service_code]
        if payer_id in self.target_qpa_multiple_by_payer:
            return self.target_qpa_multiple_by_payer[payer_id]
        return self.target_qpa_multiple_default

    def anesthesia_range(self, code: str) -> tuple[str, str] | None:
        if len(code) != 5 or not code.isdigit():
            return None
        for low, high in self.anesthesia_ranges:
            if low <= code <= high:
                return (low, high)
        return None


DEFAULT_RULES = RulesProfile()
