from datetime import date
from decimal import Decimal

import pytest

from conftest import make_claim, make_dataset
from idr_case_workflow.businessdays import add_business_days
from idr_case_workflow.deadlines import COOLING_OFF, INELIGIBLE, evaluate, evaluate_case
from idr_case_workflow.eligibility import ELIGIBLE, NEEDS_REVIEW, NOT_ELIGIBLE
from idr_case_workflow.models import Determination, FixedClock

AS_OF = date(2026, 12, 4)
NOTICE_FOR_FEB5 = add_business_days(date(2027, 2, 5), -29)


def screen(claim, as_of=AS_OF, *others):
    status = evaluate_case(make_dataset(claim, *others), claim.case_id, as_of)
    return status, status.eligibility


def rules_hit(elig, outcome):
    return [r.rule for r in elig.reasons if r.outcome == outcome]


def test_clean_claim_is_eligible():
    _, elig = screen(make_claim(remit_received_date=date(2026, 11, 30)))
    assert elig.status == ELIGIBLE
    assert all(r.rule and r.text for r in elig.reasons)


@pytest.mark.parametrize(
    ("overrides", "rule_word"),
    [
        ({"service_type": "ground_ambulance"}, "Covered services"),
        ({"service_type": "lab_only"}, "Covered services"),
        ({"payer_id": "OMA"}, "Plan types"),
        ({"payer_id": "PCM"}, "Plan types"),
        ({"state": "XE"}, "Specified state law"),
        ({"payer_id": "NGT", "plan_id": "NGT-PLAN-01", "state": "XD"}, "Specified state law"),
        (
            {"service_type": "nonemergency_innetwork_facility", "consent_waiver_signed": True},
            "Notice-and-consent",
        ),
        ({"date_of_service": date(2021, 12, 31)}, "Service date"),
        ({"duplicate_of": "T-0999"}, "Not already under negotiation"),
    ],
)
def test_each_rejection_type_names_its_rule(overrides, rule_word):
    claim = make_claim(remit_received_date=date(2026, 11, 30), **overrides)
    status, elig = screen(claim)
    assert elig.status == NOT_ELIGIBLE
    assert any(rule_word in r for r in rules_hit(elig, NOT_ELIGIBLE))
    assert status.stage == INELIGIBLE
    assert "Do not file federal IDR" in status.next_action


def test_ground_ambulance_reason_text():
    _, elig = screen(make_claim(service_type="ground_ambulance"))
    assert "Ground ambulance is not covered" in elig.problems[0].text


def test_self_funded_plan_without_opt_in_is_federal():
    _, elig = screen(make_claim(payer_id="NGT", state="XE", remit_received_date=date(2026, 11, 30)))
    # Elkridge's specified state law reaches fully insured plans only; NGT did not opt in there.
    assert elig.status == ELIGIBLE


def test_consent_on_emergency_needs_review():
    _, elig = screen(make_claim(consent_waiver_signed=True, remit_received_date=date(2026, 11, 30)))
    assert elig.status == NEEDS_REVIEW


def test_missing_qpa_needs_review_and_says_what_is_missing():
    _, elig = screen(make_claim(qpa=None, remit_received_date=date(2026, 11, 30)))
    assert elig.status == NEEDS_REVIEW
    assert any("QPA missing" in r.text for r in elig.problems)


def test_missing_remit_date_needs_review():
    status, elig = screen(make_claim(remit_received_date=None))
    assert elig.status == NEEDS_REVIEW
    assert "Record the date" in status.next_action


# Remit Thu Oct 15, 2026 -> notice deadline Fri Nov 27, 2026.
def test_notice_exactly_on_deadline_is_on_time():
    _, elig = screen(make_claim(notice_sent_date=date(2026, 11, 27)))
    assert elig.status == ELIGIBLE


def test_notice_one_day_late_is_ineligible():
    _, elig = screen(make_claim(notice_sent_date=date(2026, 11, 28)))
    assert elig.status == NOT_ELIGIBLE
    assert any("Open negotiation notice" in r for r in rules_hit(elig, NOT_ELIGIBLE))


def test_notice_window_closed_without_notice():
    _, elig = screen(make_claim(), date(2026, 11, 30))
    assert elig.status == NOT_ELIGIBLE


def _initiated(day):
    return make_claim(
        remit_received_date=date(2026, 12, 15),
        notice_sent_date=NOTICE_FOR_FEB5,
        initiated_date=day,
    )


@pytest.mark.parametrize(
    ("initiated", "status", "word"),
    [
        (date(2027, 2, 5), NOT_ELIGIBLE, "too early"),
        (date(2027, 2, 8), ELIGIBLE, "inside the window"),
        (date(2027, 2, 11), ELIGIBLE, "inside the window"),
        (date(2027, 2, 12), NOT_ELIGIBLE, "too late"),
    ],
)
def test_initiation_window_boundaries(initiated, status, word):
    _, elig = screen(_initiated(initiated), date(2027, 2, 12))
    assert elig.status == status
    assert any(word in r.text for r in elig.reasons)


def test_initiation_window_missed_without_filing():
    _, elig = screen(_initiated(None), date(2027, 2, 12))
    assert elig.status == NOT_ELIGIBLE
    assert any("closed on Thu Feb 11, 2027" in r.text for r in elig.problems)


def _cooling_pair(code_b="99285", payer_b="BWH"):
    det = Determination(
        date(2027, 2, 4),
        False,
        "provider",
        Decimal("600"),
        Decimal("400"),
        post_decision_payment_date=date(2027, 2, 20),
    )
    a = make_claim(
        "T-A",
        notice_sent_date=date(2026, 11, 2),
        initiated_date=date(2026, 12, 15),
        offer_submitted_date=date(2026, 12, 20),
        determination=det,
    )
    # Negotiation for B ends Fri Mar 5, 2027, inside A's cooling-off (Feb 4 - May 4).
    b = make_claim(
        "T-B",
        service_code=code_b,
        payer_id=payer_b,
        remit_received_date=date(2027, 1, 4),
        notice_sent_date=add_business_days(date(2027, 3, 5), -29),
    )
    return a, b


def test_cooling_off_hold_same_code_same_payer():
    a, b = _cooling_pair()
    statuses = {s.case_id: s for s in evaluate(make_dataset(a, b), FixedClock(date(2027, 3, 10)))}
    assert statuses["T-A"].stage == COOLING_OFF
    sb = statuses["T-B"]
    assert sb.stage == COOLING_OFF
    assert sb.eligibility.status == NEEDS_REVIEW
    assert "Wed May 5, 2027" in sb.next_action and "Wed Jun 16, 2027" in sb.next_action


def test_cooling_off_resubmission_window_opens_after_cooling_off():
    a, b = _cooling_pair()
    statuses = {s.case_id: s for s in evaluate(make_dataset(a, b), date(2027, 5, 5))}
    assert statuses["T-B"].stage == "IDR_WINDOW_OPEN"
    assert statuses["T-B"].deadline == date(2027, 6, 16)


@pytest.mark.parametrize(("code", "payer"), [("99284", "BWH"), ("99285", "QMT")])
def test_no_hold_for_other_code_or_payer(code, payer):
    a, b = _cooling_pair(code, payer)
    statuses = {s.case_id: s for s in evaluate(make_dataset(a, b), date(2027, 3, 10))}
    assert statuses["T-B"].eligibility.hold is None
    assert statuses["T-B"].stage == "IDR_WINDOW_OPEN"
