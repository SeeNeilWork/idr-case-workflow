from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from conftest import PAYERS, make_claim
from idr_case_workflow.factors import check_text, classify_evidence
from idr_case_workflow.models import EvidenceItem
from idr_case_workflow.offers import (
    batch_fees,
    build_offer,
    pct_of_qpa,
    render_offer,
    single_fees,
    usd,
)
from idr_case_workflow.rules import DEFAULT_RULES

AS_OF = date(2026, 12, 4)
EVIDENCE = (
    EvidenceItem("acuity_complexity", "Patient presented in shock; high-complexity care."),
    EvidenceItem("market_share", "The group staffs most emergency shifts in the region."),
    EvidenceItem("good_faith_contracting", "Two documented contract offers in 2025."),
    EvidenceItem("billed_charges", "The full charge for this visit was $1,200.00."),
    EvidenceItem("usual_customary", "Offer is 80% of usual and customary charges."),
    EvidenceItem("public_payor_rates", "Offer equals 300% of the Medicare fee schedule."),
    EvidenceItem("teaching_case_mix", "Affiliated teaching program."),
    EvidenceItem("other_credible", "Payer billed amounts elsewhere are higher."),
    EvidenceItem("astrology", "Mercury was in retrograde."),
)


def test_offer_dollars_and_percent_of_qpa():
    offer = build_offer(make_claim(), PAYERS["BWH"], AS_OF)
    assert offer.amount == Decimal("600.00")
    assert offer.pct_of_qpa == Decimal("150.0")
    assert offer.gap_to_paid == Decimal("250.00")  # 600 - (300 paid + 50 cost share)
    assert offer.assumed_payer_offer == Decimal("400.00")
    assert offer.dollars_at_stake == Decimal("200.00")
    assert offer.expected_recovery == Decimal("150.00")  # 0.5 * 250 + 0.5 * 50


def test_percent_of_qpa_rounding_and_zero_qpa():
    assert pct_of_qpa(Decimal("512.34"), Decimal("399.71")) == Decimal("128.2")
    with pytest.raises(ValueError):
        pct_of_qpa(Decimal("1"), Decimal("0"))


def test_target_multiple_by_code_then_payer():
    rules = replace(
        DEFAULT_RULES,
        target_qpa_multiple_by_payer={"BWH": Decimal("1.30")},
        target_qpa_multiple_by_code={"99291": Decimal("1.10")},
    )
    assert build_offer(make_claim(), PAYERS["BWH"], AS_OF, rules).pct_of_qpa == Decimal("130.0")
    coded = build_offer(make_claim(service_code="99291"), PAYERS["BWH"], AS_OF, rules)
    assert coded.amount == Decimal("440.00")


def test_prohibited_factors_flagged_and_kept_out_of_rationale():
    offer = build_offer(make_claim(evidence=EVIDENCE), PAYERS["BWH"], AS_OF)
    blocked = {nu.item.factor for nu in offer.not_usable}
    assert blocked == {
        "billed_charges",
        "usual_customary",
        "public_payor_rates",
        "teaching_case_mix",
        "other_credible",
        "astrology",
    }
    assert all(nu.reason.startswith("NOT USABLE") for nu in offer.not_usable)
    assert check_text(offer.rationale) == []
    for word in ("Medicare", "customary", "billed", "$1,200.00"):
        assert word not in offer.rationale
    assert "QPA" in offer.rationale and "not a presumption" in offer.rationale
    assert "Patient presented in shock" in offer.rationale
    text = render_offer(offer)
    assert "OFFER: $600.00 = 150.0% of QPA" in text and "NOT USABLE" in text


def test_rationale_without_evidence_still_addresses_qpa():
    offer = build_offer(make_claim(), PAYERS["BWH"], AS_OF)
    assert "No additional permitted factors" in offer.rationale
    assert "QPA" in offer.rationale
    assert "(none)" in render_offer(offer)


def test_teaching_factor_usable_for_facilities():
    usable, _ = classify_evidence([EVIDENCE[6]], is_facility=True)
    assert usable == [EVIDENCE[6]]


@pytest.mark.parametrize(
    "text",
    [
        "usual and customary",
        "UCR data",
        "Medicaid rate",
        "TRICARE",
        "charge master",
        "what would have been billed",
        "public-payer benchmarks",
    ],
)
def test_check_text_catches_prohibited_wording(text):
    assert check_text(text)


def test_break_even_small_claim_not_worth_filing_alone():
    offer = build_offer(make_claim(), PAYERS["BWH"], AS_OF)
    assert offer.fees.total == Decimal("535.00")  # $15 admin + $520 midpoint entity fee
    assert not offer.worth_filing
    assert "Not worth filing alone" in offer.break_even_note


def test_break_even_large_claim_worth_filing():
    offer = build_offer(make_claim(qpa=Decimal("5000.00")), PAYERS["BWH"], AS_OF)
    assert offer.worth_filing
    assert "clears break-even" in offer.break_even_note


def test_missing_qpa_raises():
    with pytest.raises(ValueError, match="QPA is missing"):
        build_offer(make_claim(qpa=None), PAYERS["BWH"], AS_OF)


def test_admin_fee_changes_on_june_11_2026():
    assert single_fees(date(2026, 6, 10)).admin_fee == Decimal("115.00")
    assert single_fees(date(2026, 6, 11)).admin_fee == Decimal("15.00")


@pytest.mark.parametrize(
    ("items", "entity"),
    [(2, "720.50"), (25, "720.50"), (26, "883.00"), (50, "883.00"), (51, "1045.50")],
)
def test_batched_entity_fee_tiers(items, entity):
    assert batch_fees(items, AS_OF).entity_fee == Decimal(entity)


def test_batch_fees_needs_items_and_usd_formats_negative():
    with pytest.raises(ValueError):
        batch_fees(0, AS_OF)
    assert usd(Decimal("-12.5")) == "-$12.50"
