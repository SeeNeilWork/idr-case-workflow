from dataclasses import replace
from datetime import date

import pytest

from conftest import PAYERS, make_claim, make_dataset
from idr_case_workflow.batching import (
    payer_entity_key,
    render_batch_plan,
    similar_condition,
    suggest_batches,
    validate_batch,
)
from idr_case_workflow.data import load_dataset
from idr_case_workflow.deadlines import evaluate
from idr_case_workflow.generate import DEMO_AS_OF

# Notice Mon Nov 2, 2026 -> negotiation ends Tue Dec 15 -> initiate Dec 16 to Dec 21, 2026.
INIT = date(2026, 12, 16)


def item(n: int, **overrides):
    base = {
        "patient_id": f"PT-{n:05d}",
        "encounter_id": f"ENC-{n:06d}",
        "notice_sent_date": date(2026, 11, 2),
        "date_of_service": date(2026, 10, 1),
    }
    base.update(overrides)
    return make_claim(f"B-{n:03d}", **base)


def check(claims, init=INIT):
    return validate_batch(claims, PAYERS, init)


def test_fifty_line_items_ok_fifty_one_rejected():
    ok, reasons = check([item(i) for i in range(50)])
    assert ok, reasons
    ok, problems = check([item(i) for i in range(51)])
    assert not ok
    assert any("51 line items exceeds the 50-item cap" in p for p in problems)


def test_add_on_codes_do_not_count_toward_cap():
    claims = [item(i, add_on_codes=("99140",)) for i in range(50)]
    assert check(claims)[0]


def test_same_tin_different_npi_ok_different_tin_and_npi_rejected():
    assert check([item(1), item(2, provider_npi="9999000002")])[0]
    ok, problems = check([item(1), item(2, provider_npi="9999000002", provider_tin="99-0000002")])
    assert not ok and any(p.startswith("A:") for p in problems)


def test_self_funded_plans_sharing_a_tpa_are_rejected():
    a = item(1, payer_id="NGT", plan_id="NGT-PLAN-01")
    b = item(2, payer_id="QMT", plan_id="QMT-PLAN-01")
    ok, problems = check([a, b])
    assert not ok
    assert any(p.startswith("B:") and "TPA is not enough" in p for p in problems)


def test_fully_insured_same_issuer_across_employer_plans_ok():
    ok, reasons = check([item(1, plan_id="BWH-EMP-A"), item(2, plan_id="BWH-EMP-B")])
    assert ok
    assert "B: same payer entity (issuer BWH)." in reasons


def test_payer_entity_key():
    assert payer_entity_key(item(1, plan_id="NGT-PLAN-02"), PAYERS["NGT"]) == (
        "self-funded plan NGT-PLAN-02"
    )
    assert payer_entity_key(item(1), PAYERS["BWH"]) == "issuer BWH"


def test_one_patient_one_encounter():
    a = item(1, service_code="99285", patient_id="PT-00777", encounter_id="ENC-1")
    b = item(2, service_code="99291", patient_id="PT-00777", encounter_id="ENC-1")
    ok, reasons = check([a, b])
    assert ok
    assert "one patient, one encounter" in reasons[2]


def test_same_code_many_patients():
    ok, reasons = check([item(1), item(2), item(3)])
    assert ok and "same service code 99285" in reasons[2]


def test_anesthesia_same_range_ok_different_ranges_rejected():
    ok, reasons = check([item(1, service_code="00840"), item(2, service_code="00860")])
    assert ok and "00800-00882" in reasons[2]
    ok, problems = check([item(1, service_code="00840"), item(2, service_code="01961")])
    assert not ok and any(p.startswith("C:") for p in problems)


def test_similar_condition_none_for_unrelated_codes():
    assert similar_condition([item(1), item(2, service_code="99291")]) is None


def test_furnishing_spread_30th_bd_ok_31st_bd_rejected():
    # Thu Oct 1, 2026 is day 1; Columbus Day and Veterans Day skipped -> day 30 is Fri Nov 13.
    assert check([item(1), item(2, date_of_service=date(2026, 11, 13))])[0]
    ok, problems = check([item(1), item(2, date_of_service=date(2026, 11, 16))])
    assert not ok and any(p.startswith("D:") and "B-002" in p for p in problems)


def test_initiation_outside_an_items_window_rejected():
    ok, problems = check([item(1), item(2)], init=date(2026, 12, 22))
    assert not ok and any("negotiation does not end within 4 BD" in p for p in problems)


def test_bundled_arrangement_and_old_negotiation_and_single_rejected():
    ok, problems = check([item(1), item(2, bundled_arrangement=True)])
    assert not ok and any("bundled payment arrangement" in p for p in problems)
    ok, problems = check([item(1), item(2, notice_sent_date=date(2026, 10, 30))])
    assert not ok and any("only that batching rule is modeled" in p for p in problems)
    assert not check([item(1)])[0]


def test_suggest_batches_splits_at_fifty():
    claims = [item(i) for i in range(55)] + [item(99, service_code="99291")]
    ds = make_dataset(*claims)
    plan = suggest_batches(ds, evaluate(ds, date(2026, 12, 4)), date(2026, 12, 4))
    assert [len(b.case_ids) for b in plan.batches] == [50, 5]
    assert all(b.savings > 0 for b in plan.batches)
    assert plan.cannot_batch == (("B-099", plan.cannot_batch[0][1]),)
    assert "file as single" in plan.cannot_batch[0][1]
    assert "BATCH-01  50 items" in render_batch_plan(plan)


def test_bundled_dataset_batches_are_valid_and_largest_first():
    ds = load_dataset()
    statuses = evaluate(ds, DEMO_AS_OF)
    plan = suggest_batches(ds, statuses, DEMO_AS_OF)
    sizes = [len(b.case_ids) for b in plan.batches]
    assert sizes == sorted(sizes, reverse=True)
    for b in plan.batches:
        claims = [s.claim for s in statuses if s.case_id in b.case_ids]
        assert validate_batch(claims, ds.payers, b.initiation_date)[0]
        assert b.initiation_date >= DEMO_AS_OF
    assert plan.total_savings > 0
    assert any("bundled" in reason for _, reason in plan.cannot_batch)


@pytest.mark.parametrize("code", ["99140", "1234", "ABCDE"])
def test_anesthesia_range_rejects_non_primary_codes(code):
    from idr_case_workflow.rules import DEFAULT_RULES

    assert DEFAULT_RULES.anesthesia_range(code) is None
    assert replace(DEFAULT_RULES).anesthesia_range("01961") == ("01958", "01969")
