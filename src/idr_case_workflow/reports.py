"""Plain-text reports for the CLI and the demo (fixed width, ASCII, no timestamps)."""

from __future__ import annotations

import textwrap
from collections import Counter
from dataclasses import fields
from datetime import date

from .businessdays import add_business_days, business_day_window, fmt
from .deadlines import RISKS, STAGES, CaseStatus
from .eligibility import ELIGIBLE, NEEDS_REVIEW, NOT_ELIGIBLE
from .models import Dataset
from .rules import DEFAULT_RULES, RulesProfile
from .timeline import cooling_off_period

WIDTH = 100
RISK_ORDER = {r: i for i, r in enumerate(RISKS)}


def rule_line(char: str = "=") -> str:
    return char * WIDTH


def wrap_text(text: str, width: int = WIDTH) -> str:
    """Wrap lines longer than ``width``; continuation lines get 4 extra spaces of indent."""
    out: list[str] = []
    for line in text.splitlines():
        line = line.rstrip()
        if len(line) <= width:
            out.append(line)
            continue
        indent = " " * (len(line) - len(line.lstrip()) + 4)
        out.extend(
            textwrap.wrap(
                line,
                width=width,
                subsequent_indent=indent,
                break_long_words=False,
                break_on_hyphens=False,
            )
        )
    return "\n".join(out)


def render_screen(statuses: list[CaseStatus], only: str | None = None) -> str:
    counts = Counter(s.eligibility.status for s in statuses)
    lines = [
        "ELIGIBILITY SCREEN",
        f"  {ELIGIBLE} {counts[ELIGIBLE]}   {NOT_ELIGIBLE} {counts[NOT_ELIGIBLE]}   "
        f"{NEEDS_REVIEW} {counts[NEEDS_REVIEW]}",
        "",
    ]
    for s in statuses:
        if only and s.eligibility.status != only:
            continue
        c = s.claim
        lines.append(f"  {c.case_id}  {s.eligibility.status:<13} {c.payer_id:<4} {c.service_code}")
        for r in s.eligibility.problems:
            lines.append(f"      - {r.rule}: {r.text}")
    return "\n".join(lines)


def reason_summary(statuses: list[CaseStatus]) -> str:
    counts: Counter[tuple[str, str]] = Counter()
    for s in statuses:
        for r in s.eligibility.problems:
            counts[(r.outcome, r.rule)] += 1
    lines = ["  Reasons found (a claim can have more than one):"]
    for (outcome, rule), n in sorted(counts.items(), key=lambda kv: (kv[0][0], -kv[1], kv[0][1])):
        lines.append(f"    {n:>3}  {outcome:<13} {rule}")
    return "\n".join(lines)


def sort_by_urgency(statuses: list[CaseStatus]) -> list[CaseStatus]:
    return sorted(
        statuses,
        key=lambda s: (RISK_ORDER[s.risk], s.deadline or date.max, s.case_id),
    )


def render_deadlines(
    statuses: list[CaseStatus],
    stage: str | None = None,
    risk: str | None = None,
    limit: int | None = None,
) -> str:
    rows = [s for s in statuses if (not stage or s.stage == stage) and (not risk or s.risk == risk)]
    rows = sort_by_urgency(rows)
    if limit is not None:
        rows = rows[:limit]
    lines = [f"  {'Case':<10}{'Stage':<24}{'Deadline':<18}{'Days':<13}{'Risk':<10}Next action"]
    for s in rows:
        deadline = fmt(s.deadline) if s.deadline else "-"
        lines.append(
            f"  {s.case_id:<10}{s.stage:<24}{deadline:<18}{s.days_left_label:<13}{s.risk:<10}"
        )
        lines.append(f"      {s.next_action}")
    return "\n".join(lines)


def stage_and_risk_counts(statuses: list[CaseStatus]) -> str:
    stages = Counter(s.stage for s in statuses)
    risks = Counter(s.risk for s in statuses)
    lines = ["  Cases by stage:"]
    for st in STAGES:
        lines.append(f"    {st:<24}{stages[st]:>4}")
    lines.append("  Risk flags: " + "  ".join(f"{r} {risks[r]}" for r in RISKS))
    return "\n".join(lines)


def render_rules(rules: RulesProfile = DEFAULT_RULES) -> str:
    lines = [
        f"RULES PROFILE: {rules.name}",
        f"  researched_on: {rules.researched_on.isoformat()}",
        "  Federal IDR process only. Simplified. Not legal advice.",
        "",
        "  Settings:",
    ]
    skip = {"name", "researched_on", "sources", "uncertainties", "fees", "anesthesia_ranges"}
    for f in fields(rules):
        if f.name in skip:
            continue
        value = getattr(rules, f.name)
        if isinstance(value, frozenset):
            value = ", ".join(sorted(value))
        elif hasattr(value, "items"):
            value = "; ".join(f"{k}={v}" for k, v in value.items()) or "(none)"
        lines.append(f"    {f.name:<34}{value}")
    lines.append(
        "    anesthesia_ranges                 "
        + ", ".join(f"{lo}-{hi}" for lo, hi in rules.anesthesia_ranges)
    )
    fees = rules.fees
    lines += [
        "",
        f"  Fees ({fees.label}):",
        "    Administrative fee per party per dispute: "
        + "; ".join(f"{amt} from {d.isoformat()}" for d, amt in fees.admin_fee_table),
        f"    Single entity fee range {fees.single_entity_fee.low}-{fees.single_entity_fee.high}, "
        f"assumed {fees.assumed_single_entity_fee}",
        f"    Batched entity fee range {fees.batched_entity_fee.low}-"
        f"{fees.batched_entity_fee.high}, assumed {fees.assumed_batched_entity_fee}",
        f"    Per additional 25 line items (from the 26th) {fees.batched_per_25_fee.low}-"
        f"{fees.batched_per_25_fee.high}, assumed {fees.assumed_batched_per_25_fee}",
        "",
        "  Known uncertainties:",
    ]
    lines += [f"    - {u}" for u in rules.uncertainties]
    lines += ["", "  Sources:"]
    lines += [f"    {s}" for s in rules.sources]
    return "\n".join(lines)


def render_calendar_examples(rules: RulesProfile = DEFAULT_RULES) -> str:
    neg_end = date(2027, 2, 5)
    window = business_day_window(add_business_days(neg_end, 1, rules), 4, rules)
    single = cooling_off_period(date(2027, 2, 4), False, None, rules)
    batched = cooling_off_period(date(2027, 2, 12), True, date(2026, 11, 2), rules)
    return "\n".join(
        [
            "CALENDAR CHECKS (business day = not Sat, Sun or a federal holiday)",
            f"  Negotiation ends {fmt(neg_end)} -> initiate IDR {fmt(window.first)} to "
            f"{fmt(window.last)}",
            f"  Single determination {fmt(single.start)} -> cooling-off ends {fmt(single.end)}",
            f"      -> resubmission window {fmt(single.resubmit.first)} to "
            f"{fmt(single.resubmit.last)} (Memorial Day skipped)",
            f"  Batched determination {fmt(batched.start)} -> cooling-off ends {fmt(batched.end)}",
            f"      -> resubmission window {fmt(batched.resubmit.first)} to "
            f"{fmt(batched.resubmit.last)} (Washington's Birthday skipped)",
        ]
    )


def render_dataset_summary(ds: Dataset) -> str:
    counts = Counter(c.payer_id for c in ds.claims)
    lines = [
        f"DATASET: {len(ds.claims)} synthetic claims for {ds.provider.name}",
        f"  NPI {ds.provider.npi}, TIN {ds.provider.tin} (fake identifiers)",
        "  Payers:",
    ]
    for pid, payer in ds.payers.items():
        tpa = f", TPA {payer.tpa}" if payer.tpa else ""
        lines.append(f"    {pid:<4} {payer.name:<46}{payer.plan_type}{tpa}  ({counts[pid]} claims)")
    lines.append(
        "  States: "
        + ", ".join(
            f"{s.code} {s.name}"
            + (" [specified state law]" if s.specified_state_law_plan_types else "")
            for s in ds.states.values()
        )
    )
    return "\n".join(lines)
