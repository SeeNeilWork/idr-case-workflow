from datetime import date
from decimal import Decimal

import pytest

from conftest import make_claim, make_dataset
from idr_case_workflow import deadlines as d
from idr_case_workflow.businessdays import add_business_days
from idr_case_workflow.models import Determination, Extension

AS_OF = date(2027, 2, 9)  # Tuesday
NOTICE_FOR_FEB5 = add_business_days(date(2027, 2, 5), -29)


@pytest.mark.parametrize(
    ("deadline", "flag"),
    [
        (date(2027, 2, 8), d.OVERDUE),  # one day late
        (date(2027, 2, 9), d.DUE_TODAY),  # exactly on the deadline
        (date(2027, 2, 12), d.AT_RISK),  # 3 BD left
        (date(2027, 2, 16), d.OK),  # 4 BD left (Presidents Day skipped)
        (None, d.OK),
    ],
)
def test_risk_flag_boundaries(deadline, flag):
    assert d.risk_flag(deadline, AS_OF) == flag


def _det(day, paid=None, provider_wins=True):
    return Determination(
        day,
        False,
        "provider" if provider_wins else "payer",
        Decimal("600"),
        Decimal("320"),
        post_decision_payment_date=paid,
    )


CASES = {
    "NEW": (make_claim("NEW", remit_received_date=date(2027, 2, 8)), d.NEW_DENIAL_OR_PAYMENT),
    "NOTICE": (
        make_claim("NOTICE", remit_received_date=date(2027, 1, 4)),
        d.NEGOTIATION_NOTICE_DUE,
    ),
    "NEG": (
        make_claim("NEG", remit_received_date=date(2027, 1, 4), notice_sent_date=date(2027, 1, 20)),
        d.IN_NEGOTIATION,
    ),
    "WINDOW": (
        make_claim(
            "WINDOW", remit_received_date=date(2026, 12, 15), notice_sent_date=NOTICE_FOR_FEB5
        ),
        d.IDR_WINDOW_OPEN,
    ),
    "SELECT": (
        make_claim(
            "SELECT",
            remit_received_date=date(2026, 12, 15),
            notice_sent_date=NOTICE_FOR_FEB5,
            initiated_date=date(2027, 2, 8),
        ),
        d.ENTITY_SELECTION,
    ),
    "OFFERS": (
        make_claim("OFFERS", notice_sent_date=date(2026, 11, 2), initiated_date=date(2026, 12, 16)),
        d.OFFERS_DUE,
    ),
    "AWAIT": (
        make_claim(
            "AWAIT",
            notice_sent_date=date(2026, 11, 2),
            initiated_date=date(2026, 12, 16),
            offer_submitted_date=date(2026, 12, 22),
        ),
        d.AWAITING_DECISION,
    ),
    "DECIDED": (
        make_claim(
            "DECIDED",
            service_code="99291",
            notice_sent_date=date(2026, 11, 2),
            initiated_date=date(2026, 12, 16),
            determination=_det(date(2027, 2, 1)),
        ),
        d.DECIDED_PAYMENT_DUE,
    ),
    "COOL": (
        make_claim(
            "COOL",
            service_code="99284",
            notice_sent_date=date(2026, 11, 2),
            initiated_date=date(2026, 12, 16),
            determination=_det(date(2027, 1, 20), date(2027, 2, 1)),
        ),
        d.COOLING_OFF,
    ),
    "CLOSED": (
        make_claim(
            "CLOSED",
            service_code="99283",
            notice_sent_date=date(2026, 6, 1),
            initiated_date=date(2026, 7, 15),
            determination=_det(date(2026, 9, 1), date(2026, 9, 20)),
        ),
        d.PAID_CLOSED,
    ),
    "SETTLED": (
        make_claim(
            "SETTLED",
            notice_sent_date=date(2027, 1, 4),
            settled_date=date(2027, 1, 20),
            settled_amount=Decimal("450"),
        ),
        d.SETTLED,
    ),
    "INELIG": (make_claim("INELIG", payer_id="OMA"), d.INELIGIBLE),
}


def test_every_stage_from_hand_built_cases():
    ds = make_dataset(*(c for c, _ in CASES.values()))
    got = {s.case_id: s for s in d.evaluate(ds, AS_OF)}
    for case_id, (_, stage) in CASES.items():
        assert got[case_id].stage == stage, case_id
    assert {stage for _, stage in CASES.values()} == set(d.STAGES)


def test_next_action_and_days_left_labels():
    ds = make_dataset(*(c for c, _ in CASES.values()))
    got = {s.case_id: s for s in d.evaluate(ds, AS_OF)}
    window = got["WINDOW"]
    assert window.deadline == date(2027, 2, 11)
    assert window.days_left == 2 and window.unit == "BD"
    assert window.days_left_label == "2 BD left"
    assert window.risk == d.AT_RISK
    assert window.next_action == "Initiate IDR by Thu Feb 11, 2027"
    decided = got["DECIDED"]
    assert decided.unit == "CD" and decided.deadline == date(2027, 3, 3)
    assert "owes $250.00" in decided.next_action  # 600 - (300 + 50)
    assert got["NOTICE"].next_action.startswith("Send open negotiation notice by")
    assert got["INELIG"].days_left_label == "-"
    assert got["SETTLED"].is_open_dispute is False
    assert got["NEG"].is_open_dispute is True


def test_overdue_label_and_repayment_when_payer_wins():
    claim = make_claim(
        "REPAY",
        notice_sent_date=date(2026, 11, 2),
        initiated_date=date(2026, 12, 16),
        determination=_det(date(2027, 1, 4), provider_wins=False),
    )
    status = d.evaluate_case(make_dataset(claim), "REPAY", AS_OF)
    assert status.risk == d.OVERDUE
    assert status.days_left_label == "6 CD late"
    assert "Repay $30.00" in status.next_action  # 320 - 350


def test_extension_shows_in_next_action():
    ext = Extension("initiation", date(2027, 2, 19), "synthetic disaster declaration")
    claim = make_claim(
        "EXT",
        remit_received_date=date(2026, 12, 15),
        notice_sent_date=NOTICE_FOR_FEB5,
        extension=ext,
    )
    status = d.evaluate_case(make_dataset(claim), "EXT", date(2027, 2, 16))
    assert status.stage == d.IDR_WINDOW_OPEN
    assert status.eligibility.status == "ELIGIBLE"
    assert "EXTENSION GRANTED" in status.next_action


def test_unknown_case_raises_key_error():
    with pytest.raises(KeyError):
        d.evaluate_case(make_dataset(make_claim()), "NOPE", AS_OF)
