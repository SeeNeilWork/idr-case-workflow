"""Batching helper for disputes whose open negotiation began on or after Nov 1, 2026.

Only that batching rule is modeled. A batch may hold at most 50 line items (add-on
codes and modifiers do not count) and ALL of these must hold:

A. same billing provider group (same NPI or TIN);
B. same payer entity (self-funded: the same plan, not merely the same TPA;
   fully insured: the same issuer, even across employer plans);
C. a similar condition: one patient and one encounter, OR the same service code,
   OR anesthesia services in the same Category I CPT range;
D. all items furnished within the same 30-business-day period beginning on the
   first item's date of service, and each item's open negotiation ended within
   4 business days of the initiation date (i.e. the initiation date sits inside
   every item's initiation window).

Not modeled: the cooling-off exceptions to D, and the older batching rule.
A bundled payment arrangement is one single determination, never a batch.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from .businessdays import Window, business_day_window, fmt
from .deadlines import IDR_WINDOW_OPEN, IN_NEGOTIATION, CaseStatus
from .eligibility import ELIGIBLE
from .models import Claim, Dataset, Payer
from .offers import FeeEstimate, batch_fees, single_fees, usd
from .rules import DEFAULT_RULES, RulesProfile
from .timeline import build_timeline

SAME_ENCOUNTER = "one patient, one encounter"
SAME_CODE = "same service code"
ANES_RANGE = "anesthesia services in the same CPT code range"
CRITERIA_ORDER = (SAME_CODE, ANES_RANGE, SAME_ENCOUNTER)


def payer_entity_key(claim: Claim, payer: Payer) -> str:
    """Self-funded plans batch by plan (not TPA); fully insured by issuer."""
    if payer.plan_type == "self_funded":
        return f"self-funded plan {claim.plan_id}"
    return f"issuer {payer.payer_id}"


def similar_condition(claims: list[Claim], rules: RulesProfile = DEFAULT_RULES) -> str | None:
    """Return the first similar-condition criterion that all claims meet, or None."""
    codes = {c.service_code for c in claims}
    if len(codes) == 1:
        return f"{SAME_CODE} {codes.pop()}"
    ranges = {rules.anesthesia_range(c.service_code) for c in claims}
    if len(ranges) == 1 and None not in ranges:
        low, high = ranges.pop()  # type: ignore[misc]
        return f"{ANES_RANGE} {low}-{high}"
    if len({c.patient_id for c in claims}) == 1 and len({c.encounter_id for c in claims}) == 1:
        return f"{SAME_ENCOUNTER} ({claims[0].patient_id}, {claims[0].encounter_id})"
    return None


def validate_batch(
    claims: list[Claim],
    payers: dict[str, Payer],
    initiation_date: date,
    rules: RulesProfile = DEFAULT_RULES,
) -> tuple[bool, list[str]]:
    """Check criteria A-D and the line-item cap. Returns (ok, reasons or problems)."""
    problems: list[str] = []
    if len(claims) < 2:
        problems.append("A batch needs at least two items.")
        return False, problems
    items = sum(c.line_items for c in claims)
    if items > rules.batch_max_line_items:
        problems.append(
            f"{items} line items exceeds the {rules.batch_max_line_items}-item cap "
            "(add-on codes and modifiers do not count)."
        )
    for c in claims:
        if c.bundled_arrangement:
            problems.append(f"{c.case_id} is a bundled payment arrangement (single determination).")
    if len({c.provider_tin for c in claims}) > 1 and len({c.provider_npi for c in claims}) > 1:
        problems.append("A: items are not from the same billing provider group (NPI or TIN).")
    keys = {payer_entity_key(c, payers[c.payer_id]) for c in claims}
    if len(keys) > 1:
        tpas = {payers[c.payer_id].tpa for c in claims}
        extra = (
            " Sharing a TPA is not enough for self-funded plans."
            if len(tpas) == 1 and (None not in tpas)
            else ""
        )
        problems.append(f"B: items are not from the same payer entity ({sorted(keys)}).{extra}")
    condition = similar_condition(claims, rules)
    if condition is None:
        problems.append("C: no similar-condition criterion is met by all items.")
    first_dos = min(c.date_of_service for c in claims)
    furnish = business_day_window(first_dos, rules.batch_furnish_period_bd, rules)
    # Services can fall on weekends; the period runs from the first date of service
    # through the 30th business day counted from it.
    late = [c.case_id for c in claims if c.date_of_service > furnish.last]
    if late:
        problems.append(
            f"D: {', '.join(late)} furnished outside the {rules.batch_furnish_period_bd}-BD "
            f"period {fmt(first_dos)} to {fmt(furnish.last)}."
        )
    for c in claims:
        if c.notice_sent_date is None or c.notice_sent_date < rules.batching_rule_start:
            problems.append(
                f"{c.case_id}: open negotiation did not begin on/after "
                f"{fmt(rules.batching_rule_start)} (only that batching rule is modeled)."
            )
            continue
        t = build_timeline(c, rules)
        assert t.initiation_window is not None and t.initiation_deadline is not None
        if not (t.initiation_window.first <= initiation_date <= t.initiation_deadline):
            problems.append(
                f"D: {c.case_id} negotiation does not end within "
                f"{rules.initiation_window_bd} BD of initiation on {fmt(initiation_date)}."
            )
    if problems:
        return False, problems
    return True, [
        f"A: same billing group (TIN {claims[0].provider_tin}).",
        f"B: same payer entity ({keys.pop()}).",
        f"C: {condition}.",
        f"D: furnished within {fmt(first_dos)} to {fmt(furnish.last)}; each negotiation "
        f"ends within {rules.initiation_window_bd} BD of initiation on {fmt(initiation_date)}.",
    ]


@dataclass(frozen=True)
class Batch:
    batch_id: str
    case_ids: tuple[str, ...]
    payer_name: str
    criterion: str
    initiation_date: date
    reasons: tuple[str, ...]
    fees: FeeEstimate
    singles_total: Decimal

    @property
    def savings(self) -> Decimal:
        return self.singles_total - self.fees.total


@dataclass(frozen=True)
class BatchPlan:
    batches: tuple[Batch, ...]
    cannot_batch: tuple[tuple[str, str], ...]  # (case_id, reason)

    @property
    def total_savings(self) -> Decimal:
        return sum((b.savings for b in self.batches), Decimal("0"))


def _windows(claim: Claim, rules: RulesProfile) -> Window:
    t = build_timeline(claim, rules)
    assert t.initiation_window is not None and t.initiation_deadline is not None
    return Window(t.initiation_window.first, t.initiation_deadline)


def _best_subset(
    members: list[Claim], as_of: date, rules: RulesProfile
) -> tuple[list[Claim], date | None]:
    best: list[Claim] = []
    best_day: date | None = None
    members = sorted(members, key=lambda c: (c.date_of_service, c.case_id))
    wins = {c.case_id: _windows(c, rules) for c in members}
    for anchor in members:
        furnish = business_day_window(anchor.date_of_service, rules.batch_furnish_period_bd, rules)
        pool = [m for m in members if anchor.date_of_service <= m.date_of_service <= furnish.last]
        days = sorted(
            {
                max(wins[m.case_id].first, as_of)
                for m in pool
                if max(wins[m.case_id].first, as_of) <= wins[m.case_id].last
            }
        )
        for day in days:
            chosen = [m for m in pool if wins[m.case_id].contains(day)]
            if len(chosen) > len(best):
                best, best_day = chosen, day
    return best[: rules.batch_max_line_items], best_day


def suggest_batches(
    dataset: Dataset,
    statuses: list[CaseStatus],
    as_of: date,
    rules: RulesProfile = DEFAULT_RULES,
) -> BatchPlan:
    cannot: list[tuple[str, str]] = []
    pool: list[Claim] = []
    for s in statuses:
        c = s.claim
        if s.stage not in (IN_NEGOTIATION, IDR_WINDOW_OPEN):
            continue
        if s.eligibility.status != ELIGIBLE:
            cannot.append((c.case_id, f"eligibility is {s.eligibility.status}"))
        elif c.bundled_arrangement:
            cannot.append((c.case_id, "bundled payment arrangement: one single determination"))
        elif c.notice_sent_date is None or c.notice_sent_date < rules.batching_rule_start:
            cannot.append(
                (
                    c.case_id,
                    f"negotiation began before {fmt(rules.batching_rule_start)}; "
                    "older batching rule not modeled, file as single",
                )
            )
        else:
            pool.append(c)

    batches: list[Batch] = []
    while True:
        best: list[Claim] = []
        best_day: date | None = None
        best_rank: tuple = ()
        groups: dict[tuple[str, str, str, str], list[Claim]] = {}
        for c in pool:
            base = (c.provider_tin, payer_entity_key(c, dataset.payers[c.payer_id]))
            groups.setdefault((*base, SAME_CODE, c.service_code), []).append(c)
            rng = rules.anesthesia_range(c.service_code)
            if rng:
                groups.setdefault((*base, ANES_RANGE, "-".join(rng)), []).append(c)
            groups.setdefault(
                (*base, SAME_ENCOUNTER, f"{c.patient_id}/{c.encounter_id}"), []
            ).append(c)
        for key in sorted(groups):
            members = groups[key]
            if len(members) < 2:
                continue
            subset, day = _best_subset(members, as_of, rules)
            rank = (len(subset), -CRITERIA_ORDER.index(key[2]))
            if len(subset) >= 2 and (not best or rank > best_rank):
                best, best_day, best_rank = subset, day, rank
        if not best or best_day is None:
            break
        ok, reasons = validate_batch(best, dataset.payers, best_day, rules)
        if not ok:  # pragma: no cover - the search only builds valid batches
            raise AssertionError(reasons)
        fees = batch_fees(sum(c.line_items for c in best), best_day, rules)
        singles = sum((single_fees(best_day, rules).total for _ in best), Decimal("0"))
        batches.append(
            Batch(
                batch_id=f"BATCH-{len(batches) + 1:02d}",
                case_ids=tuple(c.case_id for c in best),
                payer_name=dataset.payers[best[0].payer_id].name,
                criterion=reasons[2][3:].rstrip("."),
                initiation_date=best_day,
                reasons=tuple(reasons),
                fees=fees,
                singles_total=singles,
            )
        )
        chosen = {c.case_id for c in best}
        pool = [c for c in pool if c.case_id not in chosen]

    for c in sorted(pool, key=lambda c: c.case_id):
        cannot.append(
            (
                c.case_id,
                "no other eligible claim shares payer entity, a similar "
                "condition and timing; file as single",
            )
        )
    cannot.sort()
    return BatchPlan(tuple(batches), tuple(cannot))


def render_batch_plan(plan: BatchPlan) -> str:
    lines = ["SUGGESTED BATCHES (negotiation began on/after Nov 1, 2026; largest first)"]
    if not plan.batches:
        lines.append("  (none)")
    for b in plan.batches:
        lines.append(
            f"  {b.batch_id}  {len(b.case_ids)} items  {b.payer_name}  initiate "
            f"{fmt(b.initiation_date)}"
        )
        lines.append(f"    Why valid: {b.criterion}")
        for r in b.reasons:
            lines.append(f"      {r}")
        lines.append(f"    Cases: {', '.join(b.case_ids)}")
        lines.append(
            f"    Fees: batch {usd(b.fees.total)} vs singles {usd(b.singles_total)} "
            f"-> saves {usd(b.savings)}"
        )
    lines.append(f"  Estimated total fee savings vs filing singles: {usd(plan.total_savings)}")
    lines.append("  Not modeled: cooling-off exceptions to the timing rule; older batching rule.")
    lines.append("")
    lines.append(f"CANNOT BATCH ({len(plan.cannot_batch)} open claims)")
    for case_id, reason in plan.cannot_batch:
        lines.append(f"  {case_id}: {reason}")
    return "\n".join(lines)
