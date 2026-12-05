"""Offer builder: offer dollars and percent of QPA, fees, break-even and a rationale draft.

The target multiple of QPA in the rules profile is an ILLUSTRATIVE placeholder, not a
recommendation. The rationale uses only permitted factors plus the QPA, which is
always addressed as a required consideration (not a presumption).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from .factors import PERMITTED, NotUsable, check_text, classify_evidence
from .models import Claim, EvidenceItem, Payer
from .rules import DEFAULT_RULES, RulesProfile

CENT = Decimal("0.01")


def money(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def usd(value: Decimal) -> str:
    sign = "-" if value < 0 else ""
    return f"{sign}${abs(value):,.2f}"


def pct_of_qpa(amount: Decimal, qpa: Decimal) -> Decimal:
    if qpa <= 0:
        raise ValueError("QPA must be positive to express an offer as a percent of QPA")
    return (amount / qpa * 100).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class FeeEstimate:
    filing: str
    line_items: int
    admin_fee: Decimal
    entity_fee: Decimal

    @property
    def total(self) -> Decimal:
        return self.admin_fee + self.entity_fee


def single_fees(initiation_date: date, rules: RulesProfile = DEFAULT_RULES) -> FeeEstimate:
    f = rules.fees
    return FeeEstimate("single", 1, f.admin_fee(initiation_date), f.assumed_single_entity_fee)


def batch_fees(
    line_items: int, initiation_date: date, rules: RulesProfile = DEFAULT_RULES
) -> FeeEstimate:
    """Batched entity fee plus a tier fee per additional 25 line items from the 26th."""
    if line_items < 1:
        raise ValueError("a batch needs at least one line item")
    f = rules.fees
    extra_blocks = math.ceil(max(0, line_items - 25) / 25)
    entity = f.assumed_batched_entity_fee + extra_blocks * f.assumed_batched_per_25_fee
    return FeeEstimate("batched", line_items, f.admin_fee(initiation_date), entity)


@dataclass(frozen=True)
class Offer:
    case_id: str
    service_code: str
    qpa: Decimal
    billed: Decimal
    paid: Decimal
    cost_share: Decimal
    target_multiple: Decimal
    amount: Decimal
    pct_of_qpa: Decimal
    gap_to_paid: Decimal
    assumed_payer_offer: Decimal
    dollars_at_stake: Decimal
    recovery_if_win: Decimal
    recovery_if_lose: Decimal
    expected_recovery: Decimal
    fees: FeeEstimate
    expected_fees: Decimal
    worth_filing: bool
    break_even_note: str
    rationale: str
    usable_evidence: tuple[EvidenceItem, ...]
    not_usable: tuple[NotUsable, ...]
    rationale_source: str = "template"


def draft_rationale(claim: Claim, amount: Decimal, pct: Decimal, usable: list[EvidenceItem]) -> str:
    """Deterministic, template-based rationale from permitted factors and the QPA only."""
    assert claim.qpa is not None
    lines = [
        f"Offer for service code {claim.service_code}: {usd(amount)}, which is {pct}% of the QPA.",
        f"QPA: the qualifying payment amount reported by the payer is {usd(claim.qpa)}. "
        "The IDR entity must consider the QPA. It is a required consideration, not a "
        "presumption, and the factors below explain why the offer differs from it.",
    ]
    if usable:
        for item in usable:
            lines.append(f"- {PERMITTED[item.factor]}: {item.text}")
    else:
        lines.append("No additional permitted factors were documented for this case.")
    text = "\n".join(lines)
    hits = check_text(text)
    if hits:  # pragma: no cover - classify_evidence already removes these
        raise ValueError(f"rationale would mention a prohibited factor: {hits[0].matched}")
    return text


def build_offer(
    claim: Claim,
    payer: Payer,
    as_of: date,
    rules: RulesProfile = DEFAULT_RULES,
    fees: FeeEstimate | None = None,
) -> Offer:
    if claim.qpa is None:
        raise ValueError(f"{claim.case_id}: QPA is missing; cannot build an offer")
    qpa = claim.qpa
    multiple = rules.target_multiple(payer.payer_id, claim.service_code)
    amount = money(qpa * multiple)
    pct = pct_of_qpa(amount, qpa)
    total_paid = claim.paid + claim.patient_cost_share
    payer_offer = money(qpa * rules.assumed_payer_offer_qpa_multiple)
    p = rules.assumed_win_probability
    win = amount - total_paid
    lose = payer_offer - total_paid
    expected = money(p * win + (1 - p) * lose)
    fee = fees or single_fees(claim.initiated_date or as_of, rules)
    # Admin fee is never refunded; the winner's entity fee is returned.
    expected_fees = money(fee.admin_fee + (1 - p) * fee.entity_fee)
    worth = expected >= fee.total
    if worth:
        note = (
            f"Expected recovery {usd(expected)} is at or above total fees {usd(fee.total)}; "
            "filing clears break-even under these assumptions."
        )
    else:
        note = (
            f"Not worth filing alone: expected recovery {usd(expected)} is below total fees "
            f"{usd(fee.total)}. Consider batching or settling."
        )
    usable, blocked = classify_evidence(claim.evidence)
    return Offer(
        case_id=claim.case_id,
        service_code=claim.service_code,
        qpa=qpa,
        billed=claim.billed,
        paid=claim.paid,
        cost_share=claim.patient_cost_share,
        target_multiple=multiple,
        amount=amount,
        pct_of_qpa=pct,
        gap_to_paid=amount - total_paid,
        assumed_payer_offer=payer_offer,
        dollars_at_stake=amount - payer_offer,
        recovery_if_win=win,
        recovery_if_lose=lose,
        expected_recovery=expected,
        fees=fee,
        expected_fees=expected_fees,
        worth_filing=worth,
        break_even_note=note,
        rationale=draft_rationale(claim, amount, pct, usable),
        usable_evidence=tuple(usable),
        not_usable=tuple(blocked),
    )


def render_offer(offer: Offer, rules: RulesProfile = DEFAULT_RULES) -> str:
    p = rules.assumed_win_probability
    lines = [
        f"OFFER BUILDER - {offer.case_id} (service code {offer.service_code})",
        f"  QPA (payer-reported, not recomputed) {usd(offer.qpa):>14}",
        f"  Initial payment                      {usd(offer.paid):>14}",
        f"  Patient cost sharing                 {usd(offer.cost_share):>14}",
        f"  Billed (internal reference only, NOT USABLE in rationale) {usd(offer.billed)}",
        f"  Target multiple of QPA (ILLUSTRATIVE, not a recommendation) {offer.target_multiple}x",
        f"  OFFER: {usd(offer.amount)} = {offer.pct_of_qpa}% of QPA",
        f"  Gap to amount already paid (incl. cost sharing) {usd(offer.gap_to_paid)}",
        f"  Assumed payer offer ({rules.assumed_payer_offer_qpa_multiple}x QPA) "
        f"{usd(offer.assumed_payer_offer)}; dollars at stake {usd(offer.dollars_at_stake)}",
        f"  Recovery if we win {usd(offer.recovery_if_win)}; if payer wins "
        f"{usd(offer.recovery_if_lose)}; expected at {p * 100:.0f}% (illustrative) "
        f"{usd(offer.expected_recovery)}",
        f"  Fees ({offer.fees.filing}, {rules.fees.label}): admin {usd(offer.fees.admin_fee)} + "
        f"entity {usd(offer.fees.entity_fee)} = {usd(offer.fees.total)}; "
        f"expected after refund-to-winner {usd(offer.expected_fees)}",
        f"  Break-even: {offer.break_even_note}",
        "",
        f"RATIONALE DRAFT ({offer.rationale_source}; permitted factors and QPA only)",
    ]
    lines += ["  " + line for line in offer.rationale.splitlines()]
    lines.append("")
    lines.append("NOT USABLE (kept out of the rationale)")
    if offer.not_usable:
        for nu in offer.not_usable:
            lines.append(f"  - [{nu.item.factor}] {nu.item.text}")
            lines.append(f"      {nu.reason}")
    else:
        lines.append("  (none)")
    return "\n".join(lines)
