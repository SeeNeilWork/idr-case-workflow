"""Fictional reference data and dataset load/save (JSON and CSV, UTF-8 always).

Every name, ID, NPI and TIN here is invented. No real people, payers or providers.
"""

from __future__ import annotations

import csv
import json
from dataclasses import asdict, fields
from datetime import date
from decimal import Decimal
from importlib import resources
from pathlib import Path
from typing import Any

from .models import Claim, Dataset, Determination, EvidenceItem, Extension, Payer, Provider, State

SYNTHETIC_NOTICE = "SYNTHETIC DEMO DATA, NOT LEGAL ADVICE"

PROVIDER = Provider(
    name="Halverson Ridge Acute Care Partners",
    npi="9999000001",
    tin="99-0000001",
    specialty="emergency medicine and anesthesia (fictional group)",
)

PAYERS: dict[str, Payer] = {
    p.payer_id: p
    for p in (
        Payer("BWH", "Brightwater Health Plan", "fully_insured"),
        Payer("CVM", "Corvane Mutual", "fully_insured"),
        Payer("LKS", "Larkspur Health Issuer", "fully_insured"),
        Payer(
            "NGT",
            "Northgate Benefits Trust (self-funded)",
            "self_funded",
            tpa="Fernhollow Plan Administrators",
            opted_into_state_law=("XE",),
        ),
        Payer(
            "QMT",
            "Quillmont Works Employee Plan (self-funded)",
            "self_funded",
            tpa="Fernhollow Plan Administrators",
        ),
        Payer("OMA", "Ostrander Medicare Advantage", "medicare_advantage"),
        Payer("PCM", "Pelham Community Medicaid Plan", "medicaid_managed_care"),
    )
}

STATES: dict[str, State] = {
    s.code: s
    for s in (
        State("XW", "Westmarch (fictional)"),
        State("XD", "Dunmore (fictional)"),
        State("XE", "Elkridge (fictional)", specified_state_law_plan_types=("fully_insured",)),
    )
}

_DATE_FIELDS = {
    "date_of_service",
    "remit_received_date",
    "notice_sent_date",
    "settled_date",
    "initiated_date",
    "offer_submitted_date",
}
_MONEY_FIELDS = {"billed", "paid", "patient_cost_share", "qpa", "settled_amount"}
_TUPLE_FIELDS = {"modifiers", "add_on_codes"}
_BOOL_FIELDS = {"bundled_arrangement", "consent_waiver_signed", "filed_as_batch"}


def _jsonable(value: Any) -> Any:
    if isinstance(value, (date, Decimal)):
        return str(value)
    if isinstance(value, tuple):
        return [_jsonable(v) for v in value]
    if isinstance(value, dict):
        return {k: _jsonable(v) for k, v in value.items()}
    return value


def claim_to_dict(claim: Claim) -> dict[str, Any]:
    return _jsonable(asdict(claim))


def _opt_date(value: Any) -> date | None:
    return date.fromisoformat(value) if value else None


def _opt_money(value: Any) -> Decimal | None:
    return Decimal(str(value)) if value not in (None, "") else None


def claim_from_dict(raw: dict[str, Any]) -> Claim:
    data: dict[str, Any] = {}
    for f in fields(Claim):
        if f.name not in raw:
            continue
        value = raw[f.name]
        if f.name in _DATE_FIELDS:
            value = _opt_date(value)
        elif f.name in _MONEY_FIELDS:
            value = _opt_money(value)
        elif f.name in _TUPLE_FIELDS:
            value = tuple(value or ())
        elif f.name in _BOOL_FIELDS:
            value = bool(value)
        elif f.name == "determination" and value:
            value = Determination(
                determination_date=date.fromisoformat(value["determination_date"]),
                batched=bool(value["batched"]),
                prevailing_party=value["prevailing_party"],
                provider_offer=Decimal(value["provider_offer"]),
                payer_offer=Decimal(value["payer_offer"]),
                post_decision_payment_date=_opt_date(value.get("post_decision_payment_date")),
            )
        elif f.name == "extension" and value:
            value = Extension(
                value["applies_to"], date.fromisoformat(value["new_deadline"]), value["reason"]
            )
        elif f.name == "evidence":
            value = tuple(EvidenceItem(e["factor"], e["text"]) for e in value or ())
        elif value == "":
            value = None
        data[f.name] = value
    return Claim(**data)


def dataset_to_dict(ds: Dataset) -> dict[str, Any]:
    return {
        "meta": ds.meta,
        "provider": asdict(ds.provider),
        "payers": [_jsonable(asdict(p)) for p in ds.payers.values()],
        "states": [_jsonable(asdict(s)) for s in ds.states.values()],
        "claims": [claim_to_dict(c) for c in ds.claims],
    }


def dataset_from_dict(raw: dict[str, Any]) -> Dataset:
    payers = {
        p["payer_id"]: Payer(
            p["payer_id"],
            p["name"],
            p["plan_type"],
            p.get("tpa"),
            tuple(p.get("opted_into_state_law") or ()),
        )
        for p in raw["payers"]
    }
    states = {
        s["code"]: State(s["code"], s["name"], tuple(s.get("specified_state_law_plan_types") or ()))
        for s in raw["states"]
    }
    return Dataset(
        provider=Provider(**raw["provider"]),
        payers=payers,
        states=states,
        claims=tuple(claim_from_dict(c) for c in raw["claims"]),
        meta=dict(raw.get("meta", {})),
    )


def dumps_json(ds: Dataset) -> str:
    return json.dumps(dataset_to_dict(ds), indent=1, ensure_ascii=False) + "\n"


def save_json(ds: Dataset, path: Path) -> None:
    path.write_text(dumps_json(ds), encoding="utf-8")


_CSV_JSON_FIELDS = ("determination", "extension", "evidence")


def save_csv(ds: Dataset, path: Path) -> None:
    """Claims only; payers, states and provider come from the built-in reference data."""
    names = [f.name for f in fields(Claim)]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=names)
        writer.writeheader()
        for claim in ds.claims:
            row = claim_to_dict(claim)
            for key in names:
                value = row[key]
                if key in _CSV_JSON_FIELDS:
                    row[key] = json.dumps(value, ensure_ascii=False) if value else ""
                elif key in _TUPLE_FIELDS:
                    row[key] = "|".join(value)
                elif key in _BOOL_FIELDS:
                    row[key] = "1" if value else ""
                elif value is None:
                    row[key] = ""
            writer.writerow(row)


def load_csv(path: Path) -> Dataset:
    claims = []
    with path.open("r", encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            raw: dict[str, Any] = dict(row)
            for key in _CSV_JSON_FIELDS:
                raw[key] = json.loads(raw[key]) if raw.get(key) else None
            for key in _TUPLE_FIELDS:
                raw[key] = [v for v in (raw.get(key) or "").split("|") if v]
            for key in _BOOL_FIELDS:
                raw[key] = raw.get(key) == "1"
            if raw.get("evidence") is None:
                raw["evidence"] = []
            claims.append(claim_from_dict(raw))
    return Dataset(
        PROVIDER,
        dict(PAYERS),
        dict(STATES),
        tuple(claims),
        {"source": path.name, "notice": SYNTHETIC_NOTICE},
    )


def load_dataset(path: Path | None = None) -> Dataset:
    """Load a JSON or CSV dataset; with no path, load the bundled default dataset."""
    if path is None:
        text = (
            resources.files("idr_case_workflow")
            .joinpath("data/default_dataset.json")
            .read_text(encoding="utf-8")
        )
        return dataset_from_dict(json.loads(text))
    if not path.exists():
        raise FileNotFoundError(f"dataset file not found: {path}")
    if path.suffix.lower() == ".csv":
        return load_csv(path)
    if path.suffix.lower() == ".json":
        return dataset_from_dict(json.loads(path.read_text(encoding="utf-8")))
    raise ValueError(f"unsupported dataset format {path.suffix!r}; use .json or .csv")
