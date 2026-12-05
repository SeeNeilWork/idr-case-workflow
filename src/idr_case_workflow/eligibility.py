"""Eligibility screen: ELIGIBLE / NOT ELIGIBLE / NEEDS REVIEW with plain-English reasons.

Every reason names the rule it comes from in plain words. The screen covers the
federal process only; state processes and non-covered plans are flagged, not modeled.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from .businessdays import fmt
from .models import Claim, Dataset
from .rules import DEFAULT_RULES, RulesProfile
from .timeline import CoolingOffHold, Timeline

ELIGIBLE = "ELIGIBLE"
NOT_ELIGIBLE = "NOT ELIGIBLE"
NEEDS_REVIEW = "NEEDS REVIEW"
PASS = "PASS"


@dataclass(frozen=True)
class Reason:
    outcome: str  # PASS, NOT ELIGIBLE or NEEDS REVIEW
    rule: str  # the rule, named in plain words
    text: str

    def render(self) -> str:
        return f"[{self.outcome}] {self.rule}: {self.text}"


@dataclass(frozen=True)
class EligibilityResult:
    case_id: str
    status: str
    reasons: tuple[Reason, ...]
    hold: CoolingOffHold | None = None

    @property
    def problems(self) -> tuple[Reason, ...]:
        return tuple(r for r in self.reasons if r.outcome != PASS)


def screen_claim(
    claim: Claim,
    timeline: Timeline,
    dataset: Dataset,
    as_of: date,
    hold: CoolingOffHold | None = None,
    rules: RulesProfile = DEFAULT_RULES,
) -> EligibilityResult:
    """Screen one claim. ``claim`` should already be masked to ``as_of``."""
    reasons: list[Reason] = []
    add = reasons.append
    payer = dataset.payers[claim.payer_id]
    state = dataset.states[claim.state]

    # 1. Covered service type
    rule = "Covered services (emergency, OON at in-network facility, air ambulance)"
    if claim.service_type in rules.covered_service_types:
        add(Reason(PASS, rule, f"{rules.covered_service_types[claim.service_type]}."))
    elif claim.service_type == "ground_ambulance":
        add(Reason(NOT_ELIGIBLE, rule, "Ground ambulance is not covered by federal IDR."))
    else:
        add(Reason(NOT_ELIGIBLE, rule, f"Service type {claim.service_type!r} is not covered."))

    # 2. Plan types the federal rules do not reach (simplified table)
    rule = "Plan types outside federal IDR (simplified table)"
    if payer.plan_type in rules.excluded_plan_types:
        label = rules.excluded_plan_types[payer.plan_type]
        add(Reason(NOT_ELIGIBLE, rule, f"{payer.name} is {label}; federal IDR does not apply."))
    else:
        add(Reason(PASS, rule, f"{payer.name} is a {payer.plan_type.replace('_', ' ')} plan."))

    # 3. Specified state law
    rule = "Specified state law (state process instead of federal)"
    if payer.plan_type in state.specified_state_law_plan_types:
        add(
            Reason(
                NOT_ELIGIBLE,
                rule,
                f"{state.name} has a specified state law for {payer.plan_type.replace('_', ' ')}"
                " plans; use the state process.",
            )
        )
    elif payer.plan_type == "self_funded" and claim.state in payer.opted_into_state_law:
        add(
            Reason(
                NOT_ELIGIBLE,
                rule,
                f"{payer.name} opted in to the {state.name} specified state law; "
                "use the state process.",
            )
        )
    else:
        add(Reason(PASS, rule, f"No specified state law applies in {state.name} for this plan."))

    # 4. Notice and consent
    rule = "Notice-and-consent (patient waived balance-billing protections)"
    if claim.consent_waiver_signed and claim.service_type in rules.no_consent_service_types:
        add(
            Reason(
                NEEDS_REVIEW,
                rule,
                "A consent form is on file, but notice-and-consent generally cannot be used "
                "for this service type. Verify whether the consent is valid.",
            )
        )
    elif claim.consent_waiver_signed:
        add(
            Reason(
                NOT_ELIGIBLE,
                rule,
                "Patient gave proper notice-and-consent, so the claim cannot use IDR.",
            )
        )
    else:
        add(Reason(PASS, rule, "No consent waiver on file."))

    # 5. Service date
    rule = "Service date on or after the No Surprises Act start"
    if claim.date_of_service < rules.min_service_date:
        add(
            Reason(
                NOT_ELIGIBLE,
                rule,
                f"Service on {fmt(claim.date_of_service)} is before {fmt(rules.min_service_date)}.",
            )
        )
    else:
        add(Reason(PASS, rule, f"Service on {fmt(claim.date_of_service)}."))

    # 6. Not already in dispute
    rule = "Not already under negotiation or decided"
    if claim.duplicate_of:
        add(
            Reason(
                NOT_ELIGIBLE, rule, f"This item is already in dispute under {claim.duplicate_of}."
            )
        )

    # 7. Missing data
    rule = "Required data present"
    if claim.qpa is None:
        add(Reason(NEEDS_REVIEW, rule, "QPA missing from the remit; request it from the payer."))
    if claim.remit_received_date is None:
        add(
            Reason(
                NEEDS_REVIEW,
                rule,
                "Date the initial payment or denial was received is missing; the notice "
                "window cannot be computed.",
            )
        )

    if claim.settled_date is None and claim.determination is None:
        reasons.extend(_deadline_checks(claim, timeline, as_of, hold, rules))

    outcomes = {r.outcome for r in reasons}
    if NOT_ELIGIBLE in outcomes:
        status = NOT_ELIGIBLE
    elif NEEDS_REVIEW in outcomes:
        status = NEEDS_REVIEW
    else:
        status = ELIGIBLE
    return EligibilityResult(claim.case_id, status, tuple(reasons), hold)


def _deadline_checks(
    claim: Claim,
    t: Timeline,
    as_of: date,
    hold: CoolingOffHold | None,
    rules: RulesProfile,
) -> list[Reason]:
    out: list[Reason] = []
    notice_rule = f"Open negotiation notice within {rules.notice_window_bd} business days"
    if t.notice_deadline is not None:
        if claim.notice_sent_date is not None:
            if claim.notice_sent_date > t.notice_deadline:
                out.append(
                    Reason(
                        NOT_ELIGIBLE,
                        notice_rule,
                        f"Notice sent {fmt(claim.notice_sent_date)}, after the "
                        f"deadline of {fmt(t.notice_deadline)}.",
                    )
                )
            else:
                out.append(
                    Reason(
                        PASS,
                        notice_rule,
                        f"Notice sent {fmt(claim.notice_sent_date)} (deadline "
                        f"{fmt(t.notice_deadline)}).",
                    )
                )
        elif as_of > t.notice_deadline:
            out.append(
                Reason(
                    NOT_ELIGIBLE,
                    notice_rule,
                    f"The notice window closed on {fmt(t.notice_deadline)} and no notice was sent.",
                )
            )

    if t.negotiation is None or t.initiation_window is None or t.initiation_deadline is None:
        return out

    init_rule = (
        f"Initiate IDR in the {rules.initiation_window_bd}-business-day window after "
        "open negotiation"
    )
    cool_rule = "Cooling-off (same service code, same payer)"
    first, last = t.initiation_window.first, t.initiation_deadline
    if hold is not None:
        first, last = hold.cooling_off.resubmit.first, hold.cooling_off.resubmit.last
        if claim.initiated_date is None and as_of < first:
            out.append(
                Reason(
                    NEEDS_REVIEW,
                    cool_rule,
                    f"Negotiation ended during the cooling-off from "
                    f"{hold.blocking_case} (ends {fmt(hold.cooling_off.end)}). "
                    f"Hold; initiate between {fmt(first)} and {fmt(last)}.",
                )
            )
            return out

    if claim.initiated_date is not None:
        if claim.initiated_date < first:
            out.append(
                Reason(
                    NOT_ELIGIBLE,
                    init_rule,
                    f"Initiated {fmt(claim.initiated_date)}, before the window opened "
                    f"on {fmt(first)} (too early).",
                )
            )
        elif claim.initiated_date > last:
            out.append(
                Reason(
                    NOT_ELIGIBLE,
                    init_rule,
                    f"Initiated {fmt(claim.initiated_date)}, after the window closed "
                    f"on {fmt(last)} (too late).",
                )
            )
        else:
            out.append(
                Reason(
                    PASS,
                    init_rule,
                    f"Initiated {fmt(claim.initiated_date)} inside the window "
                    f"{fmt(first)} to {fmt(last)}.",
                )
            )
    elif as_of > last:
        out.append(
            Reason(
                NOT_ELIGIBLE,
                init_rule,
                f"The initiation window closed on {fmt(last)} without a filing.",
            )
        )
    elif as_of > t.negotiation.last:
        out.append(Reason(PASS, init_rule, f"Window open {fmt(first)} to {fmt(last)}."))
    return out
