"""Portfolio dashboard: CLI table and a static single-file HTML page (no JavaScript)."""

from __future__ import annotations

import html
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from .batching import BatchPlan
from .businessdays import fmt
from .deadlines import DUE_TODAY, OVERDUE, RISKS, STAGES, CaseStatus
from .models import Dataset
from .offers import build_offer, single_fees, usd
from .rules import DEFAULT_RULES, RulesProfile

ZERO = Decimal("0")


@dataclass(frozen=True)
class PayerTotal:
    name: str
    cases: int
    offer_based: Decimal


@dataclass(frozen=True)
class DashboardData:
    as_of: date
    stage_counts: tuple[tuple[str, int], ...]
    risk_counts: tuple[tuple[str, int], ...]
    open_disputes: int
    overdue: tuple[CaseStatus, ...]
    due_this_week: tuple[CaseStatus, ...]
    qpa_based: Decimal
    offer_based: Decimal
    fees_as_singles: Decimal
    fees_after_batching: Decimal
    top_payers: tuple[PayerTotal, ...]


def compute_dashboard(
    dataset: Dataset,
    statuses: list[CaseStatus],
    as_of: date,
    plan: BatchPlan | None = None,
    rules: RulesProfile = DEFAULT_RULES,
) -> DashboardData:
    stage_counts = tuple((st, sum(1 for s in statuses if s.stage == st)) for st in STAGES)
    risk_counts = tuple((r, sum(1 for s in statuses if s.risk == r)) for r in RISKS)
    open_ = [s for s in statuses if s.is_open_dispute]
    overdue = tuple(
        sorted((s for s in statuses if s.risk == OVERDUE), key=lambda s: (s.deadline, s.case_id))
    )
    week_end = as_of + timedelta(days=6)
    due_week = tuple(
        sorted(
            (s for s in statuses if s.deadline and as_of <= s.deadline <= week_end),
            key=lambda s: (s.deadline, s.case_id),
        )
    )
    qpa_based = offer_based = fees = ZERO
    by_payer: dict[str, list[Decimal]] = {}
    for s in open_:
        c = s.claim
        if c.qpa is None:
            continue
        paid_total = c.paid + c.patient_cost_share
        qpa_based += max(c.qpa - paid_total, ZERO)
        offer = build_offer(c, dataset.payers[c.payer_id], as_of, rules)
        offer_based += offer.gap_to_paid
        fees += single_fees(as_of, rules).total
        by_payer.setdefault(c.payer_id, []).append(offer.gap_to_paid)
    top = sorted(
        (PayerTotal(dataset.payers[p].name, len(v), sum(v, ZERO)) for p, v in by_payer.items()),
        key=lambda t: (-t.offer_based, t.name),
    )[:5]
    savings = plan.total_savings if plan else ZERO
    return DashboardData(
        as_of=as_of,
        stage_counts=stage_counts,
        risk_counts=risk_counts,
        open_disputes=len(open_),
        overdue=overdue,
        due_this_week=due_week,
        qpa_based=qpa_based,
        offer_based=offer_based,
        fees_as_singles=fees,
        fees_after_batching=fees - savings,
        top_payers=tuple(top),
    )


def render_dashboard(d: DashboardData) -> str:
    lines = [f"PORTFOLIO DASHBOARD - as of {fmt(d.as_of)} (SYNTHETIC DEMO DATA)", ""]
    lines.append(f"  {'Stage':<24}{'Cases':>6}")
    for stage, n in d.stage_counts:
        lines.append(f"  {stage:<24}{n:>6}")
    lines.append(f"  {'Open disputes (money not yet decided or settled)':<50}{d.open_disputes:>6}")
    lines.append("")
    lines.append("  Risk: " + "  ".join(f"{r} {n}" for r, n in d.risk_counts))
    lines.append("")
    lines.append(f"  Overdue ({len(d.overdue)}):")
    for s in d.overdue:
        lines.append(f"    {s.case_id}  {s.stage:<22} {fmt(s.deadline):<17} {s.next_action}")  # type: ignore[arg-type]
    lines.append(
        f"  Due this week, {fmt(d.as_of)} to {fmt(d.as_of + timedelta(days=6))} "
        f"({len(d.due_this_week)}):"
    )
    for s in d.due_this_week:
        flag = " (today)" if s.risk == DUE_TODAY else ""
        lines.append(f"    {s.case_id}  {s.stage:<22} {fmt(s.deadline)}{flag}")  # type: ignore[arg-type]
    lines.append("")
    lines.append("  Dollars in dispute (open disputes with a QPA, above amount already paid)")
    lines.append(f"    QPA-based                                  {usd(d.qpa_based):>14}")
    lines.append(f"    Offer-based (illustrative target multiple)  {usd(d.offer_based):>14}")
    lines.append(
        f"  {'Estimated fees, every open dispute filed singly':<55}{usd(d.fees_as_singles):>14}"
    )
    lines.append(
        f"  {'Estimated fees after suggested batching':<55}{usd(d.fees_after_batching):>14}"
    )
    lines.append("")
    lines.append("  Top payers by offer-based dollars in dispute")
    for t in d.top_payers:
        lines.append(f"    {t.name:<46}{t.cases:>4} cases {usd(t.offer_based):>14}")
    return "\n".join(lines)


_CSS = (
    "body{font-family:system-ui,sans-serif;margin:2rem;color:#1d2433;max-width:960px}"
    "h1{font-size:1.4rem}h2{font-size:1.1rem;margin-top:1.6rem}"
    ".banner{background:#fff4ce;border:1px solid #e0c060;padding:.6rem;border-radius:4px}"
    "table{border-collapse:collapse;margin:.4rem 0}td,th{border:1px solid #c8ccd4;"
    "padding:.25rem .6rem;text-align:left}td.n{text-align:right}th{background:#eef1f6}"
    ".OVERDUE{color:#a4161a;font-weight:600}.DUE_TODAY{color:#b85c00;font-weight:600}"
)


def _table(head: list[str], rows: list[list[str]], numeric: set[int] | None = None) -> str:
    numeric = numeric or set()
    out = ["<table><tr>" + "".join(f"<th>{html.escape(h)}</th>" for h in head) + "</tr>"]
    for row in rows:
        cells = "".join(
            f'<td class="n">{html.escape(v)}</td>' if i in numeric else f"<td>{html.escape(v)}</td>"
            for i, v in enumerate(row)
        )
        out.append(f"<tr>{cells}</tr>")
    out.append("</table>")
    return "".join(out)


def render_dashboard_html(d: DashboardData) -> str:
    parts = [
        "<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'>",
        "<title>IDR portfolio dashboard (synthetic)</title>",
        f"<style>{_CSS}</style></head><body>",
        f"<h1>IDR portfolio dashboard - as of {html.escape(fmt(d.as_of))}</h1>",
        "<p class='banner'>SYNTHETIC DEMO DATA, NOT LEGAL ADVICE. Federal process only.</p>",
        "<h2>Cases by stage</h2>",
        _table(["Stage", "Cases"], [[s, str(n)] for s, n in d.stage_counts], {1}),
        f"<p>Open disputes: {d.open_disputes}</p>",
        "<h2>Risk</h2>",
        _table(["Risk", "Cases"], [[r, str(n)] for r, n in d.risk_counts], {1}),
        "<h2>Overdue</h2>",
        _table(
            ["Case", "Stage", "Deadline", "Next action"],
            [[s.case_id, s.stage, fmt(s.deadline), s.next_action] for s in d.overdue],  # type: ignore[arg-type]
        ),
        "<h2>Due this week</h2>",
        _table(
            ["Case", "Stage", "Deadline", "Risk"],
            [[s.case_id, s.stage, fmt(s.deadline), s.risk] for s in d.due_this_week],  # type: ignore[arg-type]
        ),
        "<h2>Dollars and fees</h2>",
        _table(
            ["Measure", "Amount"],
            [
                ["Dollars in dispute, QPA-based", usd(d.qpa_based)],
                ["Dollars in dispute, offer-based (illustrative)", usd(d.offer_based)],
                ["Expected fees if filed singly", usd(d.fees_as_singles)],
                ["Expected fees after suggested batching", usd(d.fees_after_batching)],
            ],
            {1},
        ),
        "<h2>Top payers by offer-based dollars in dispute</h2>",
        _table(
            ["Payer", "Cases", "Dollars"],
            [[t.name, str(t.cases), usd(t.offer_based)] for t in d.top_payers],
            {1, 2},
        ),
        "</body></html>\n",
    ]
    return "".join(parts)
