"""Seeded, deterministic synthetic dataset generator.

Claims are built from "archetypes" whose dates are computed backward from the
as-of date, so that every stage, every risk flag, several cooling-off cases and
several ineligibility reasons appear. All names and IDs are fictional.
"""

from __future__ import annotations

import random
from dataclasses import replace
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from .businessdays import add_business_days
from .data import PAYERS, PROVIDER, STATES, SYNTHETIC_NOTICE
from .models import Claim, Dataset, Determination, EvidenceItem, Extension
from .rules import DEFAULT_RULES

DEMO_AS_OF = date(2026, 12, 4)

# Illustrative base QPAs per generic service code (invented amounts).
BASE_QPA: dict[str, int] = {
    "99232": 95,
    "99243": 140,
    "99283": 120,
    "99284": 210,
    "99285": 330,
    "99291": 420,
    "00731": 480,
    "00790": 720,
    "00797": 950,
    "00812": 410,
    "00840": 690,
    "01961": 880,
    "01967": 640,
    "A0427": 520,
}
# Codes used by recently decided cases and the claims they hold in cooling-off.
# Other open archetypes avoid these so cooling-off only touches intended claims.
RESERVED_CODES = ("99283", "01967", "99291")
OPEN_CODES = ("99284", "99285", "00731", "00790", "00797", "00812", "00840", "01961")
ELIGIBLE_PAYERS = ("BWH", "CVM", "LKS", "NGT", "QMT")
ANESTHESIA = {"00731", "00790", "00797", "00812", "00840", "01961", "01967"}

CONDITIONS = (
    "chest pain with abnormal cardiac markers",
    "multi-system trauma after a vehicle collision",
    "sepsis requiring time-critical interventions",
    "acute respiratory failure",
    "an anticipated difficult airway",
)


def _d(value: float) -> Decimal:
    return Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


class _Gen:
    def __init__(self, seed: int, as_of: date) -> None:
        self.rng = random.Random(seed)
        self.as_of = as_of
        self.rows: list[dict[str, Any]] = []
        self._patients = self.rng.sample(range(100, 99999), 400)
        self._claims = self.rng.sample(range(100000, 999999), 400)

    # date helpers -------------------------------------------------------
    def bd(self, day: date, n: int) -> date:
        return add_business_days(day, n, DEFAULT_RULES)

    def back(self, n: int) -> date:
        return self.bd(self.as_of, -n)

    # building blocks ------------------------------------------------------
    def amounts(self, code: str, denied_ok: bool = True) -> dict[str, Any]:
        r = self.rng
        qpa = _d(BASE_QPA[code] * r.uniform(0.85, 1.15))
        billed = _d(float(qpa) * r.uniform(2.5, 4.5))
        if denied_ok and r.random() < 0.08:
            paid, cost = Decimal("0.00"), Decimal("0.00")
        else:
            total = float(qpa) * r.uniform(0.55, 0.98)
            cost = _d(total * r.uniform(0.0, 0.2))
            paid = _d(total) - cost
        return {"qpa": qpa, "billed": billed, "paid": paid, "patient_cost_share": cost}

    def evidence(self, code: str, billed: Decimal, qpa: Decimal) -> tuple[EvidenceItem, ...]:
        r = self.rng
        items = [
            EvidenceItem(
                "training_experience_quality",
                f"Treating clinicians average {r.randint(8, 22)} years of practice; the group's "
                "internal quality review shows outcomes above its own benchmark (synthetic).",
            ),
            EvidenceItem(
                "acuity_complexity",
                f"Patient presented with {r.choice(CONDITIONS)}; high-complexity decision "
                "making documented.",
            ),
        ]
        if r.random() < 0.6:
            items.append(
                EvidenceItem(
                    "good_faith_contracting",
                    f"The group offered network terms in {r.choice([2023, 2024])} and 2025; the "
                    "payer declined. Contracted rates for this code over the previous 4 plan "
                    f"years averaged {r.randint(118, 165)}% of the current QPA (synthetic).",
                )
            )
        if r.random() < 0.5:
            items.append(
                EvidenceItem(
                    "market_share",
                    f"The payer covers about {r.randint(22, 41)}% of commercially insured "
                    "residents in the service area (synthetic estimate).",
                )
            )
        if r.random() < 0.5:
            items.append(
                EvidenceItem(
                    "billed_charges",
                    f"Billed charge of ${billed:,.2f} is {billed / qpa:.1f}x the QPA.",
                )
            )
        if r.random() < 0.4:
            items.append(
                EvidenceItem(
                    "usual_customary",
                    f"Usual and customary charge for {code} is ${float(qpa) * 3.2:,.2f} "
                    "(80th percentile, synthetic).",
                )
            )
        if r.random() < 0.3:
            items.append(
                EvidenceItem(
                    "public_payor_rates",
                    f"The offer equals {r.randint(280, 420)}% of the Medicare fee schedule amount.",
                )
            )
        if r.random() < 0.2:
            items.append(
                EvidenceItem(
                    "other_credible",
                    "Regional commercial benchmarks place this payment below 150% of Medicare.",
                )
            )
        if r.random() < 0.15:
            items.append(
                EvidenceItem(
                    "teaching_case_mix",
                    "The hospital is a regional teaching facility with a high case-mix index.",
                )
            )
        return tuple(items)

    def add(
        self,
        tag: str,
        *,
        remit: date | None,
        payer: str | None = None,
        code: str | None = None,
        state: str | None = None,
        service_type: str | None = None,
        dos: date | None = None,
        patient: str | None = None,
        encounter: str | None = None,
        claim_no: str | None = None,
        plan_id: str | None = None,
        **extra: Any,
    ) -> dict[str, Any]:
        r = self.rng
        n = len(self.rows)
        payer = payer or r.choice(ELIGIBLE_PAYERS)
        code = code or r.choice(OPEN_CODES)
        if dos is None:
            anchor = remit or self.back(10)
            dos = anchor - timedelta(days=r.randint(8, 30))
        if plan_id is None:
            if PAYERS[payer].plan_type == "self_funded":
                plan_id = f"{payer}-PLAN-01"
            else:
                plan_id = f"{payer}-EMP-{r.randint(1, 6):02d}"
        amounts = self.amounts(code)
        row: dict[str, Any] = {
            "tag": tag,
            "claim_id": claim_no or f"CLM-{self._claims[n]:06d}",
            "patient_id": patient or f"PT-{self._patients[n]:05d}",
            "encounter_id": encounter or f"ENC-{self._claims[n] + 7:06d}",
            "payer_id": payer,
            "plan_id": plan_id,
            "state": state or r.choice(("XW", "XD")),
            "service_type": service_type
            or ("emergency" if code not in ("99243",) else "nonemergency_innetwork_facility"),
            "service_code": code,
            "date_of_service": dos,
            "remit_received_date": remit,
            "provider_npi": PROVIDER.npi,
            "provider_tin": PROVIDER.tin,
            **amounts,
        }
        if code in ANESTHESIA and r.random() < 0.3:
            row["add_on_codes"] = ("99140",)
        if code in ANESTHESIA and r.random() < 0.4:
            row["modifiers"] = ("P3",)
        row["evidence"] = self.evidence(code, amounts["billed"], amounts["qpa"])
        row.update(extra)
        self.rows.append(row)
        return row

    # archetypes ---------------------------------------------------------
    def pre_notice(self, tag: str, day_in_window: int, **kw: Any) -> dict[str, Any]:
        """as_of is business day ``day_in_window`` of the 30-BD notice window."""
        return self.add(tag, remit=self.back(day_in_window - 1), **kw)

    def negotiating(self, tag: str, day_in_negotiation: int, **kw: Any) -> dict[str, Any]:
        notice = self.back(day_in_negotiation - 1)
        remit = self.bd(notice, -self.rng.randint(2, 20))
        return self.add(tag, remit=remit, notice_sent_date=notice, **kw)

    def from_negotiation_end(self, tag: str, neg_end: date, **kw: Any) -> dict[str, Any]:
        notice = self.bd(neg_end, -29)
        remit = self.bd(notice, -self.rng.randint(2, 20))
        return self.add(tag, remit=remit, notice_sent_date=notice, **kw)

    def from_anchor(self, tag: str, anchor: date, **kw: Any) -> dict[str, Any]:
        """Initiated so that joint selection falls on ``anchor``."""
        initiated = self.bd(anchor, -3)
        neg_end = self.bd(initiated, -self.rng.randint(1, 4))
        return self.from_negotiation_end(tag, neg_end, initiated_date=initiated, **kw)

    def decided(self, tag: str, det_date: date, paid_days: int | None, **kw: Any) -> None:
        r = self.rng
        anchor = self.bd(det_date, -r.randint(15, 30))
        row = self.from_anchor(
            tag, anchor, offer_submitted_date=self.bd(anchor, r.randint(3, 9)), **kw
        )
        qpa = row["qpa"]
        provider_offer = _d(float(qpa) * 1.5)
        payer_offer = _d(float(qpa) * r.uniform(0.9, 1.05))
        winner = kw.get("_winner") or r.choice(("provider", "payer"))
        row.pop("_winner", None)
        row["determination"] = Determination(
            det_date,
            batched=bool(kw.get("filed_as_batch")),
            prevailing_party=winner,
            provider_offer=provider_offer,
            payer_offer=payer_offer,
            post_decision_payment_date=(
                det_date + timedelta(days=paid_days) if paid_days is not None else None
            ),
        )


def generate_dataset(seed: int = 42, as_of: date = DEMO_AS_OF) -> Dataset:
    g = _Gen(seed, as_of)
    r = g.rng

    # NEW_DENIAL_OR_PAYMENT: first 5 BD of the notice window (12)
    for i in range(12):
        g.pre_notice("new", 1 + i % 5)
    # NEGOTIATION_NOTICE_DUE (20): due today x2, at risk x4, rest OK
    for day in [30, 30, 29, 28, 27, 27] + [r.randint(6, 25) for _ in range(14)]:
        g.pre_notice("notice_due", day)

    # IN_NEGOTIATION (42), including batchable clusters (notice on/after Nov 2, 2026)
    for _ in range(8):  # same issuer, same code, different employer plans
        g.negotiating("neg_cluster_same_code", r.randint(10, 12), payer="BWH", code="99285")
    for code in ("00731", "00790", "00797", "00731", "00790", "00797"):  # anesthesia range
        g.negotiating("neg_cluster_anes_range", r.randint(15, 17), payer="CVM", code=code)
    for payer in ("NGT", "NGT", "NGT", "QMT", "QMT", "QMT"):  # same TPA, different plans
        g.negotiating("neg_cluster_tpa", r.randint(19, 21), payer=payer, code="99284")
    # one patient, one encounter, consecutive days, same claim
    dos = g.back(40)
    for offset, code in ((0, "99285"), (1, "99232")):
        g.negotiating(
            "neg_cluster_encounter",
            5,
            payer="LKS",
            code=code,
            dos=dos + timedelta(days=offset),
            patient="PT-00777",
            encounter="ENC-077700",
            claim_no="CLM-077700",
        )
    g.negotiating("neg_bundled", 8, payer="BWH", code="00840", bundled_arrangement=True)
    for _ in range(13):
        g.negotiating(
            "neg_single",
            r.choice((1, 2, 3, 4, 6, 7, 9, 13, 14, 18, 22, 23)),
            payer=r.choice(("BWH", "CVM", "LKS", "QMT")),
            code=r.choice(("00812", "00840", "01961")),
        )
    for _ in range(6):
        g.negotiating("neg_pre_rule", r.randint(24, 30))

    # IDR_WINDOW_OPEN (12 + 1 extension): as_of is day m of the 4-BD window
    for m in (4, 4, 4, 3, 3, 2, 2, 2, 1, 1, 1, 1):
        g.from_negotiation_end("idr_window", g.back(m))
    g.from_negotiation_end(
        "idr_window_extension",
        g.back(6),
        extension=Extension(
            "initiation",
            g.bd(as_of, 5),
            "Regional flooding closed the billing office (fictional event).",
        ),
    )

    # ENTITY_SELECTION (6): joint selection today or later
    for s in (0, 1, 1, 2, 2, 3):
        g.from_anchor("entity_selection", g.bd(as_of, 3 - s))
    # OFFERS_DUE (8 + 1 overdue): q BD since selection
    for q in (10, 9, 8, 6, 4, 3, 2, 1, 12):
        g.from_anchor("offers_due", g.back(q))
    # AWAITING_DECISION (15): offer submitted, decision due anchor + 30 BD
    for q in (30, 31, 33, 29, 28, 27, *tuple(r.randint(12, 25) for _ in range(9))):
        anchor = g.back(q)
        g.from_anchor("awaiting", anchor, offer_submitted_date=g.bd(anchor, r.randint(2, 9)))

    # DECIDED_PAYMENT_DUE (10): no payment yet; 30 CD clock
    for idx, days_ago in enumerate((30, 29, 28, 20, 14, 9, 3, 1, 34, 40)):
        g.decided(
            "payment_due",
            as_of - timedelta(days=days_ago),
            None,
            payer=r.choice(ELIGIBLE_PAYERS),
            code=RESERVED_CODES[idx % 3],
            **({"_winner": "payer"} if idx == 4 else {}),
        )
    # make one payer-prevailing case where the provider must repay
    repay = next(
        row
        for row in g.rows
        if row["tag"] == "payment_due" and row["determination"].prevailing_party == "payer"
    )
    repay["paid"] = _d(float(repay["qpa"]) * 1.08)
    repay["patient_cost_share"] = Decimal("40.00")

    # COOLING_OFF decided and paid (6), then claims held by them (5)
    cooling_rows = []
    for idx, days_ago in enumerate((35, 48, 60, 72, 80, 88)):
        payer = ("BWH", "CVM", "LKS", "NGT", "QMT", "BWH")[idx]
        code = ("99283", "01967", "99283", "99291", "99283", "01967")[idx]
        g.decided(
            "cooling_off",
            as_of - timedelta(days=days_ago),
            r.randint(6, 25),
            payer=payer,
            code=code,
            filed_as_batch=idx == 1,
        )
        cooling_rows.append(g.rows[-1])
    for row in cooling_rows[:5]:
        det = row["determination"].determination_date
        neg_end = g.bd(det, r.randint(1, 5))
        g.from_negotiation_end(
            "held_by_cooling_off", neg_end, payer=row["payer_id"], code=row["service_code"]
        )

    # PAID_CLOSED (11): decided long ago, paid, cooling-off over
    for _ in range(11):
        g.decided("paid_closed", as_of - timedelta(days=r.randint(200, 420)), r.randint(5, 29))
    # SETTLED (11)
    for _ in range(11):
        notice = g.back(r.randint(25, 120))
        g.add(
            "settled",
            remit=g.bd(notice, -r.randint(2, 15)),
            notice_sent_date=notice,
            settled_date=g.bd(notice, r.randint(5, 20)),
            settled_amount=None,
        )
        g.rows[-1]["settled_amount"] = _d(float(g.rows[-1]["qpa"]) * r.uniform(1.05, 1.3))

    # NOT ELIGIBLE (35)
    for _ in range(3):
        g.pre_notice(
            "inel_ground_ambulance", r.randint(6, 20), code="A0427", service_type="ground_ambulance"
        )
    for _ in range(3):
        g.pre_notice("inel_consent", r.randint(6, 20), code="99243", consent_waiver_signed=True)
    for payer in ("BWH", "CVM", "LKS", "NGT"):
        g.pre_notice("inel_state_law", r.randint(6, 20), payer=payer, state="XE")
    for _ in range(5):
        g.pre_notice("inel_medicare_advantage", r.randint(6, 20), payer="OMA", plan_id="OMA-MA-01")
    for _ in range(5):
        g.pre_notice("inel_medicaid", r.randint(6, 20), payer="PCM", plan_id="PCM-MCO-01")
    for _ in range(2):
        g.pre_notice("inel_pre_2022", r.randint(2, 20), dos=date(2021, 12, r.randint(1, 28)))
    for _ in range(4):
        g.add("inel_notice_missed", remit=g.back(r.randint(31, 60)))
    for _ in range(4):
        g.from_negotiation_end("inel_window_missed", g.back(r.randint(6, 20)))
    for early in (0, 1):  # initiated on or before the last day of negotiation
        neg_end = g.back(r.randint(15, 25))
        g.from_negotiation_end(
            "inel_initiated_early", neg_end, initiated_date=g.bd(neg_end, -early)
        )
    neg_end = g.back(20)
    g.from_negotiation_end("inel_initiated_late", neg_end, initiated_date=g.bd(neg_end, 6))
    for _ in range(2):
        g.negotiating("inel_duplicate", r.randint(1, 20))

    # NEEDS REVIEW (5)
    for _ in range(2):
        g.pre_notice("review_missing_qpa", r.randint(6, 25), qpa=None)
    for _ in range(2):
        g.negotiating(
            "review_missing_qpa",
            r.randint(1, 23),
            qpa=None,
            payer=r.choice(("BWH", "LKS")),
            code="00812",
        )
    g.pre_notice(
        "review_consent_emergency", r.randint(6, 20), code="99285", consent_waiver_signed=True
    )

    # shuffle so case IDs do not group by archetype, then assign IDs
    order = list(range(len(g.rows)))
    r.shuffle(order)
    rows = [g.rows[i] for i in order]
    for idx, row in enumerate(rows, start=1):
        row["case_id"] = f"IDR-{idx:04d}"
    targets = [row["case_id"] for row in rows if row["tag"] == "neg_single"]
    for row in rows:
        if row["tag"] == "inel_duplicate":
            row["duplicate_of"] = targets.pop(0)
    claims = tuple(_to_claim(row) for row in sorted(rows, key=lambda row: row["case_id"]))
    meta = {
        "notice": SYNTHETIC_NOTICE,
        "generator": "idr_case_workflow.generate",
        "seed": str(seed),
        "as_of": as_of.isoformat(),
    }
    return Dataset(PROVIDER, dict(PAYERS), dict(STATES), claims, meta)


def _to_claim(row: dict[str, Any]) -> Claim:
    data = {k: v for k, v in row.items() if k not in ("tag", "_winner")}
    claim = Claim(**data)
    if claim.qpa is None:
        claim = replace(
            claim, evidence=tuple(e for e in claim.evidence if e.factor != "billed_charges")
        )
    return claim
