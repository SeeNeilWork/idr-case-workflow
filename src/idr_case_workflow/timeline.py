"""Per-case dispute timeline: every federal clock, computed from recorded events.

This module is pure date arithmetic. It does not decide eligibility or stage.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date, timedelta

from .businessdays import (
    Window,
    add_business_days,
    business_day_window,
    calendar_day_period_end,
    fmt,
    window_after,
)
from .models import Claim, Determination
from .rules import DEFAULT_RULES, RulesProfile

EXTENDABLE = ("notice", "initiation", "offers")


@dataclass(frozen=True)
class CoolingOff:
    rule: str  # plain-English description of which cooling-off rule applied
    start: date
    end: date
    resubmit: Window
    unit: str  # "CD" or "BD" (unit of the cooling-off period itself)


def cooling_off_period(
    determination_date: date,
    batched: bool,
    negotiation_began: date | None,
    rules: RulesProfile = DEFAULT_RULES,
) -> CoolingOff:
    """Cooling-off after a determination, with the determination date as day 1."""
    new_batch_rule = (
        batched
        and negotiation_began is not None
        and negotiation_began >= rules.batched_cooling_rule_start
    )
    if new_batch_rule:
        period = business_day_window(determination_date, rules.cooling_off_batched_bd, rules)
        end = period.last
        resubmit = window_after(end, rules.cooling_off_batched_resubmit_bd, rules)
        rule = (
            f"batched determination, negotiation began on/after "
            f"{fmt(rules.batched_cooling_rule_start)}: {rules.cooling_off_batched_bd} BD"
        )
        return CoolingOff(rule, determination_date, end, resubmit, "BD")
    end = calendar_day_period_end(determination_date, rules.cooling_off_single_cd)
    resubmit = business_day_window(
        end + timedelta(days=1), rules.cooling_off_single_resubmit_bd, rules
    )
    kind = (
        "batched determination, negotiation began before the batch rule"
        if batched
        else ("single or bundled determination")
    )
    return CoolingOff(
        f"{kind}: {rules.cooling_off_single_cd} CD", determination_date, end, resubmit, "CD"
    )


@dataclass(frozen=True)
class Timeline:
    notice_window: Window | None
    notice_deadline: date | None
    negotiation: Window | None
    initiation_window: Window | None
    initiation_deadline: date | None
    joint_selection: date | None
    final_selection: date | None
    selection_anchor: date | None
    offers_due: date | None
    eligibility_call: date | None
    decision_due: date | None
    payment_due: date | None
    cooling_off: CoolingOff | None
    extension_note: str | None


def claim_as_of(claim: Claim, as_of: date) -> Claim:
    """Hide events dated after ``as_of`` so the engine sees the world as it was."""

    def seen(day: date | None) -> date | None:
        return day if day is not None and day <= as_of else None

    det = claim.determination
    if det is not None and det.determination_date > as_of:
        det = None
    elif det is not None:
        det = replace(det, post_decision_payment_date=seen(det.post_decision_payment_date))
    settled = seen(claim.settled_date)
    return replace(
        claim,
        remit_received_date=seen(claim.remit_received_date),
        notice_sent_date=seen(claim.notice_sent_date),
        settled_date=settled,
        settled_amount=claim.settled_amount if settled else None,
        initiated_date=seen(claim.initiated_date),
        offer_submitted_date=seen(claim.offer_submitted_date),
        determination=det,
    )


def build_timeline(claim: Claim, rules: RulesProfile = DEFAULT_RULES) -> Timeline:
    ext = claim.extension
    if ext is not None and ext.applies_to not in EXTENDABLE:
        raise ValueError(
            f"{claim.case_id}: extensions apply to {', '.join(EXTENDABLE)} only "
            f"(never to payment); got {ext.applies_to!r}"
        )
    ext_for = ext.applies_to if ext else None
    note = (
        f"EXTENSION GRANTED (override): {ext.applies_to} deadline moved to "
        f"{fmt(ext.new_deadline)}. Reason: {ext.reason}"
        if ext
        else None
    )

    notice_window = notice_deadline = None
    if claim.remit_received_date:
        notice_window = business_day_window(
            claim.remit_received_date, rules.notice_window_bd, rules
        )
        notice_deadline = notice_window.last
        if ext_for == "notice":
            notice_deadline = ext.new_deadline  # type: ignore[union-attr]

    negotiation = initiation_window = initiation_deadline = None
    if claim.notice_sent_date:
        negotiation = business_day_window(
            claim.notice_sent_date, rules.negotiation_period_bd, rules
        )
        initiation_window = window_after(negotiation.last, rules.initiation_window_bd, rules)
        initiation_deadline = initiation_window.last
        if ext_for == "initiation":
            initiation_deadline = ext.new_deadline  # type: ignore[union-attr]

    joint = final = anchor = offers = elig_call = decision = None
    if claim.initiated_date:
        joint = add_business_days(claim.initiated_date, rules.entity_selection_bd, rules)
        final = add_business_days(joint, rules.conflict_review_extra_bd, rules)
        anchor = joint if rules.selection_anchor == "joint" else final
        offers = add_business_days(anchor, rules.offer_bd, rules)
        if ext_for == "offers":
            offers = ext.new_deadline  # type: ignore[union-attr]
        elig_call = add_business_days(final, rules.eligibility_call_bd, rules)
        decision = add_business_days(anchor, rules.decision_bd, rules)

    payment_due = cooling = None
    det: Determination | None = claim.determination
    if det is not None:
        # "within 30 calendar days after the determination"
        payment_due = det.determination_date + timedelta(days=rules.payment_cd)
        if claim.initiated_by == "provider":
            cooling = cooling_off_period(
                det.determination_date, det.batched, claim.notice_sent_date, rules
            )

    return Timeline(
        notice_window=notice_window,
        notice_deadline=notice_deadline,
        negotiation=negotiation,
        initiation_window=initiation_window,
        initiation_deadline=initiation_deadline,
        joint_selection=joint,
        final_selection=final,
        selection_anchor=anchor,
        offers_due=offers,
        eligibility_call=elig_call,
        decision_due=decision,
        payment_due=payment_due,
        cooling_off=cooling,
        extension_note=note,
    )


@dataclass(frozen=True)
class CoolingOffHold:
    """A claim whose negotiation ended inside another dispute's cooling-off period."""

    blocking_case: str
    cooling_off: CoolingOff


def find_cooling_off_hold(
    claim: Claim,
    timeline: Timeline,
    decided: list[tuple[Claim, CoolingOff]],
) -> CoolingOffHold | None:
    """Same payer and same service code (modifiers ignored) as a provider-initiated decision."""
    if claim.determination is not None or timeline.negotiation is None:
        return None
    neg_end = timeline.negotiation.last
    for other, cooling in decided:
        if other.case_id == claim.case_id:
            continue
        if other.payer_id != claim.payer_id or other.service_code != claim.service_code:
            continue
        if cooling.start <= neg_end <= cooling.end:
            return CoolingOffHold(other.case_id, cooling)
    return None
