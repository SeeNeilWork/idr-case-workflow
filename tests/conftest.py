"""Shared test helpers: tiny hand-built datasets. Tests never read the real date."""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from idr_case_workflow.models import Claim, Dataset, Payer, Provider, State

PAYERS = {
    "BWH": Payer("BWH", "Brightwater Health Plan", "fully_insured"),
    "NGT": Payer(
        "NGT",
        "Northgate Benefits Trust",
        "self_funded",
        tpa="Fernhollow TPA",
        opted_into_state_law=("XD",),
    ),
    "QMT": Payer("QMT", "Quillmont Works Plan", "self_funded", tpa="Fernhollow TPA"),
    "OMA": Payer("OMA", "Ostrander Medicare Advantage", "medicare_advantage"),
    "PCM": Payer("PCM", "Pelham Community Medicaid Plan", "medicaid_managed_care"),
}
STATES = {
    "XW": State("XW", "Westmarch"),
    "XD": State("XD", "Dunmore"),
    "XE": State("XE", "Elkridge", specified_state_law_plan_types=("fully_insured",)),
}
PROVIDER = Provider("Halverson Ridge Acute Care Partners", "9999000001", "99-0000001", "EM")


def make_claim(case_id: str = "T-0001", **overrides: object) -> Claim:
    base = Claim(
        case_id=case_id,
        claim_id=f"CLM-{case_id}",
        patient_id="PT-00001",
        encounter_id=f"ENC-{case_id}",
        payer_id="BWH",
        plan_id="BWH-PLAN-01",
        state="XW",
        service_type="emergency",
        service_code="99285",
        date_of_service=date(2026, 10, 1),
        billed=Decimal("1200.00"),
        paid=Decimal("300.00"),
        patient_cost_share=Decimal("50.00"),
        qpa=Decimal("400.00"),
        remit_received_date=date(2026, 10, 15),
    )
    return replace(base, **overrides)


def make_dataset(*claims: Claim) -> Dataset:
    return Dataset(provider=PROVIDER, payers=dict(PAYERS), states=dict(STATES), claims=claims)


@pytest.fixture
def claim_factory():
    return make_claim


@pytest.fixture
def dataset_factory():
    return make_dataset
