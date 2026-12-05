from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from conftest import make_claim
from idr_case_workflow.businessdays import add_business_days
from idr_case_workflow.models import Determination, Extension
from idr_case_workflow.rules import DEFAULT_RULES, RulesProfile
from idr_case_workflow.timeline import build_timeline, claim_as_of, cooling_off_period

# Notice date whose 30-BD negotiation period ends Fri Feb 5, 2027.
NOTICE_FOR_FEB5 = add_business_days(date(2027, 2, 5), -29)


def test_initiation_window_example_feb_2027():
    t = build_timeline(make_claim(notice_sent_date=NOTICE_FOR_FEB5))
    assert t.negotiation.last == date(2027, 2, 5)
    assert t.initiation_window.first == date(2027, 2, 8)
    assert t.initiation_deadline == date(2027, 2, 11)


def test_initiation_window_same_with_day_one_switch_off():
    rules = replace(DEFAULT_RULES, day_one_counts_start=False)
    notice = add_business_days(date(2027, 2, 5), -30, rules)
    t = build_timeline(make_claim(notice_sent_date=notice), rules)
    assert t.negotiation.last == date(2027, 2, 5)
    assert (t.initiation_window.first, t.initiation_deadline) == (
        date(2027, 2, 8),
        date(2027, 2, 11),
    )


def test_notice_window_is_30_bd_from_remit():
    # Remit Thu Oct 15, 2026 is day 1; Veterans Day Nov 11 and Thanksgiving are skipped.
    t = build_timeline(make_claim(remit_received_date=date(2026, 10, 15)))
    assert t.notice_window.first == date(2026, 10, 15)
    assert t.notice_deadline == date(2026, 11, 27)  # Fri; Thanksgiving Nov 26 skipped


def test_selection_offers_and_decision_from_joint_selection():
    t = build_timeline(
        make_claim(notice_sent_date=NOTICE_FOR_FEB5, initiated_date=date(2027, 2, 8))
    )
    assert t.joint_selection == date(2027, 2, 11)  # 3 BD after initiation
    assert t.final_selection == t.joint_selection  # default extra lag is 0
    assert t.offers_due == date(2027, 2, 26)  # 10 BD (skips Presidents Day Feb 15)
    assert t.decision_due == date(2027, 3, 26)  # 30 BD
    assert t.eligibility_call == date(2027, 2, 19)  # 5 BD after final selection


def test_final_selection_anchor_with_conflict_review_lag():
    rules = replace(DEFAULT_RULES, selection_anchor="final", conflict_review_extra_bd=2)
    t = build_timeline(
        make_claim(notice_sent_date=NOTICE_FOR_FEB5, initiated_date=date(2027, 2, 8)), rules
    )
    assert t.final_selection == date(2027, 2, 16)
    assert t.selection_anchor == date(2027, 2, 16)
    assert t.offers_due == add_business_days(date(2027, 2, 16), 10)


def test_bad_selection_anchor_rejected():
    with pytest.raises(ValueError):
        RulesProfile(selection_anchor="maybe")
    with pytest.raises(ValueError):
        RulesProfile(assumed_win_probability=Decimal("1.5"))


def _decided(det_date: date, batched: bool, notice: date) -> object:
    det = Determination(det_date, batched, "provider", Decimal("600"), Decimal("400"))
    return make_claim(notice_sent_date=notice, initiated_date=notice, determination=det)


def test_payment_due_30_cd_crossing_month_end():
    t = build_timeline(_decided(date(2027, 1, 15), False, date(2026, 11, 2)))
    assert t.payment_due == date(2027, 2, 14)


def test_cooling_off_single_example():
    c = cooling_off_period(date(2027, 2, 4), batched=False, negotiation_began=date(2026, 11, 2))
    assert c.end == date(2027, 5, 4)
    assert (c.resubmit.first, c.resubmit.last) == (date(2027, 5, 5), date(2027, 6, 16))
    assert c.unit == "CD"


def test_cooling_off_batched_example():
    c = cooling_off_period(date(2027, 2, 12), batched=True, negotiation_began=date(2026, 11, 2))
    assert c.end == date(2027, 3, 26)
    assert (c.resubmit.first, c.resubmit.last) == (date(2027, 3, 29), date(2027, 4, 1))
    assert c.unit == "BD"


def test_batched_with_old_negotiation_uses_90_cd():
    c = cooling_off_period(date(2027, 2, 12), batched=True, negotiation_began=date(2026, 10, 30))
    assert c.unit == "CD"
    assert c.end == date(2027, 5, 12)


def test_cooling_off_only_for_initiating_party():
    claim = _decided(date(2027, 2, 4), False, date(2026, 11, 2))
    assert build_timeline(claim).cooling_off is not None
    assert build_timeline(replace(claim, initiated_by="payer")).cooling_off is None


def test_extension_override_is_labeled():
    ext = Extension("initiation", date(2027, 2, 19), "regional disaster declaration (synthetic)")
    t = build_timeline(make_claim(notice_sent_date=NOTICE_FOR_FEB5, extension=ext))
    assert t.initiation_deadline == date(2027, 2, 19)
    assert "EXTENSION GRANTED" in t.extension_note


def test_extension_never_applies_to_payment():
    ext = Extension("payment", date(2027, 3, 1), "not allowed")
    with pytest.raises(ValueError, match="never to payment"):
        build_timeline(make_claim(extension=ext))


def test_claim_as_of_hides_future_events():
    claim = _decided(date(2027, 2, 4), False, date(2026, 11, 2))
    masked = claim_as_of(claim, date(2026, 12, 1))
    assert masked.determination is None
    assert masked.notice_sent_date == date(2026, 11, 2)
