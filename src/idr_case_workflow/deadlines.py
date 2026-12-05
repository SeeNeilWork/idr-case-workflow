"""Deadline engine: stage, current deadline, days left, next action and risk flag per case.

Exactly on the deadline counts as on time; one day later is late. The as-of date is
always passed in; library code never reads the real date.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from .businessdays import business_days_between, fmt
from .eligibility import NOT_ELIGIBLE, EligibilityResult, screen_claim
from .models import Claim, Clock, Dataset
from .rules import DEFAULT_RULES, RulesProfile
from .timeline import (
    CoolingOff,
    Timeline,
    build_timeline,
    claim_as_of,
    find_cooling_off_hold,
)

NEW_DENIAL_OR_PAYMENT = "NEW_DENIAL_OR_PAYMENT"
NEGOTIATION_NOTICE_DUE = "NEGOTIATION_NOTICE_DUE"
IN_NEGOTIATION = "IN_NEGOTIATION"
IDR_WINDOW_OPEN = "IDR_WINDOW_OPEN"
ENTITY_SELECTION = "ENTITY_SELECTION"
OFFERS_DUE = "OFFERS_DUE"
AWAITING_DECISION = "AWAITING_DECISION"
DECIDED_PAYMENT_DUE = "DECIDED_PAYMENT_DUE"
PAID_CLOSED = "PAID_CLOSED"
COOLING_OFF = "COOLING_OFF"
SETTLED = "SETTLED"
INELIGIBLE = "INELIGIBLE"

STAGES: tuple[str, ...] = (
    NEW_DENIAL_OR_PAYMENT,
    NEGOTIATION_NOTICE_DUE,
    IN_NEGOTIATION,
    IDR_WINDOW_OPEN,
    ENTITY_SELECTION,
    OFFERS_DUE,
    AWAITING_DECISION,
    DECIDED_PAYMENT_DUE,
    PAID_CLOSED,
    COOLING_OFF,
    SETTLED,
    INELIGIBLE,
)
CLOSED_STAGES = frozenset({PAID_CLOSED, SETTLED, INELIGIBLE})

OVERDUE = "OVERDUE"
DUE_TODAY = "DUE_TODAY"
AT_RISK = "AT_RISK"
OK = "OK"
RISKS: tuple[str, ...] = (OVERDUE, DUE_TODAY, AT_RISK, OK)


@dataclass(frozen=True)
class CaseStatus:
    claim: Claim  # masked to the as-of date
    as_of: date
    timeline: Timeline
    eligibility: EligibilityResult
    stage: str
    deadline: date | None
    unit: str  # "BD" or "CD"
    days_left: int | None
    next_action: str
    risk: str

    @property
    def case_id(self) -> str:
        return self.claim.case_id

    @property
    def is_open_dispute(self) -> bool:
        """Money still in dispute: not settled, not decided, not ineligible."""
        return (
            self.stage not in CLOSED_STAGES
            and self.claim.determination is None
            and self.claim.settled_date is None
        )

    @property
    def days_left_label(self) -> str:
        if self.days_left is None:
            return "-"
        if self.days_left < 0:
            return f"{-self.days_left} {self.unit} late"
        return f"{self.days_left} {self.unit} left"


def risk_flag(deadline: date | None, as_of: date, rules: RulesProfile = DEFAULT_RULES) -> str:
    if deadline is None:
        return OK
    if deadline < as_of:
        return OVERDUE
    if deadline == as_of:
        return DUE_TODAY
    if business_days_between(as_of, deadline, rules) <= rules.at_risk_bd:
        return AT_RISK
    return OK


def _money(amount: object) -> str:
    return f"${amount:,.2f}"


def _stage(
    claim: Claim,
    t: Timeline,
    elig: EligibilityResult,
    payer_name: str,
    as_of: date,
    rules: RulesProfile,
) -> tuple[str, date | None, str, str]:
    """Return (stage, deadline, unit, next_action)."""
    if claim.settled_date is not None:
        return SETTLED, None, "BD", f"Settled in open negotiation on {fmt(claim.settled_date)}."
    if elig.status == NOT_ELIGIBLE:
        first = elig.problems[0] if elig.problems else None
        why = f" ({first.rule})" if first else ""
        return INELIGIBLE, None, "BD", f"Do not file federal IDR{why}."

    det = claim.determination
    if det is not None:
        total_paid = claim.paid + claim.patient_cost_share
        if det.post_decision_payment_date is None:
            diff = det.selected_amount - total_paid
            if diff >= 0:
                action = (
                    f"{payer_name} owes {_money(diff)}; confirm payment by {fmt(t.payment_due)}"
                )
            else:
                action = f"Repay {_money(-diff)} to {payer_name} by {fmt(t.payment_due)}"
            return DECIDED_PAYMENT_DUE, t.payment_due, "CD", action
        cooling: CoolingOff | None = t.cooling_off
        if cooling is not None and as_of <= cooling.end:
            return (
                COOLING_OFF,
                cooling.end,
                cooling.unit,
                f"Cooling-off: no new dispute for {claim.service_code} vs {payer_name} "
                f"through {fmt(cooling.end)}",
            )
        return PAID_CLOSED, None, "BD", "Closed: decision paid and cooling-off ended."

    if claim.initiated_date is not None:
        assert t.selection_anchor and t.offers_due and t.decision_due
        if as_of <= t.selection_anchor:
            return (
                ENTITY_SELECTION,
                t.selection_anchor,
                "BD",
                f"Watch for objection to the preferred IDR entity; selection on "
                f"{fmt(t.selection_anchor)} (silence = agreement)",
            )
        if claim.offer_submitted_date is None:
            return (
                OFFERS_DUE,
                t.offers_due,
                "BD",
                f"Submit offer (dollars and % of QPA) by {fmt(t.offers_due)}",
            )
        return (
            AWAITING_DECISION,
            t.decision_due,
            "BD",
            f"IDR entity decision due by {fmt(t.decision_due)}",
        )

    if claim.notice_sent_date is not None:
        assert t.negotiation and t.initiation_window and t.initiation_deadline
        if as_of <= t.negotiation.last:
            return (
                IN_NEGOTIATION,
                t.negotiation.last,
                "BD",
                f"Negotiate through {fmt(t.negotiation.last)}; if no deal, initiate IDR "
                f"{fmt(t.initiation_window.first)} to {fmt(t.initiation_deadline)}",
            )
        hold = elig.hold
        if hold is not None and as_of < hold.cooling_off.resubmit.first:
            w = hold.cooling_off.resubmit
            return (
                COOLING_OFF,
                hold.cooling_off.end,
                hold.cooling_off.unit,
                f"Held by cooling-off from {hold.blocking_case}; initiate {fmt(w.first)} "
                f"to {fmt(w.last)}",
            )
        last = hold.cooling_off.resubmit.last if hold else t.initiation_deadline
        return IDR_WINDOW_OPEN, last, "BD", f"Initiate IDR by {fmt(last)}"

    if t.notice_window is None or t.notice_deadline is None:
        return NEW_DENIAL_OR_PAYMENT, None, "BD", "Record the date the remit was received"
    # Business day number of as_of inside the notice window (day 1 = first day).
    day_number = business_days_between(t.notice_window.first, as_of, rules) + 1
    if as_of < t.notice_window.first or day_number <= rules.new_intake_bd:
        return (
            NEW_DENIAL_OR_PAYMENT,
            t.notice_deadline,
            "BD",
            f"Screen the remit; send open negotiation notice by {fmt(t.notice_deadline)}",
        )
    return (
        NEGOTIATION_NOTICE_DUE,
        t.notice_deadline,
        "BD",
        f"Send open negotiation notice by {fmt(t.notice_deadline)}",
    )


def evaluate(
    dataset: Dataset, as_of: date | Clock, rules: RulesProfile = DEFAULT_RULES
) -> list[CaseStatus]:
    """Evaluate every case in the dataset as of a date (or a Clock)."""
    day = as_of if isinstance(as_of, date) else as_of.today()
    masked = [claim_as_of(c, day) for c in dataset.claims]
    timelines = {c.case_id: build_timeline(c, rules) for c in masked}
    decided = [
        (c, timelines[c.case_id].cooling_off)  # type: ignore[misc]
        for c in masked
        if timelines[c.case_id].cooling_off is not None
    ]
    out: list[CaseStatus] = []
    for claim in masked:
        t = timelines[claim.case_id]
        hold = find_cooling_off_hold(claim, t, decided)  # type: ignore[arg-type]
        elig = screen_claim(claim, t, dataset, day, hold, rules)
        payer_name = dataset.payers[claim.payer_id].name
        stage, deadline, unit, action = _stage(claim, t, elig, payer_name, day, rules)
        if deadline is None:
            days_left = None
        elif unit == "CD":
            days_left = (deadline - day).days
        else:
            days_left = business_days_between(day, deadline, rules)
        if t.extension_note and stage in (NEGOTIATION_NOTICE_DUE, IDR_WINDOW_OPEN, OFFERS_DUE):
            action += " [EXTENSION GRANTED (override)]"
        out.append(
            CaseStatus(
                claim=claim,
                as_of=day,
                timeline=t,
                eligibility=elig,
                stage=stage,
                deadline=deadline,
                unit=unit,
                days_left=days_left,
                next_action=action,
                risk=risk_flag(deadline, day, rules),
            )
        )
    return out


def evaluate_case(
    dataset: Dataset, case_id: str, as_of: date, rules: RulesProfile = DEFAULT_RULES
) -> CaseStatus:
    dataset.claim(case_id)  # raises KeyError with a clear message if unknown
    for status in evaluate(dataset, as_of, rules):
        if status.case_id == case_id:
            return status
    raise KeyError(case_id)  # pragma: no cover
