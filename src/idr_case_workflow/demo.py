"""`idr demo`: the whole story on the bundled synthetic dataset, deterministic output."""

from __future__ import annotations

from datetime import date

from .batching import render_batch_plan, suggest_batches
from .businessdays import fmt
from .dashboard import compute_dashboard, render_dashboard
from .data import SYNTHETIC_NOTICE
from .deadlines import IDR_WINDOW_OPEN, evaluate
from .eligibility import ELIGIBLE
from .generate import DEMO_AS_OF
from .models import Dataset
from .offers import build_offer, render_offer
from .reports import (
    reason_summary,
    render_calendar_examples,
    render_dataset_summary,
    render_deadlines,
    rule_line,
    stage_and_risk_counts,
    wrap_text,
)
from .rules import DEFAULT_RULES, RulesProfile


def run_demo(
    dataset: Dataset, as_of: date = DEMO_AS_OF, rules: RulesProfile = DEFAULT_RULES
) -> str:
    statuses = evaluate(dataset, as_of, rules)
    plan = suggest_batches(dataset, statuses, as_of, rules)
    sections: list[str] = [
        rule_line(),
        f"IDR CASE WORKFLOW DEMO | as of {fmt(as_of)} | rules profile {rules.name} "
        f"(researched {rules.researched_on.isoformat()})",
        f"{SYNTHETIC_NOTICE}. Federal IDR process only. Fictional group, payers and states.",
        rule_line(),
        "",
        "1. " + render_calendar_examples(rules),
        "",
        "2. " + render_dataset_summary(dataset),
        "",
        "3. ELIGIBILITY SCREEN",
    ]
    counts = {
        k: sum(1 for s in statuses if s.eligibility.status == k)
        for k in ("ELIGIBLE", "NOT ELIGIBLE", "NEEDS REVIEW")
    }
    sections.append("  " + "   ".join(f"{k} {v}" for k, v in counts.items()))
    sections.append(reason_summary(statuses))
    sections += [
        "",
        "4. DEADLINES",
        stage_and_risk_counts(statuses),
        "",
        "  Most urgent 15 cases:",
        render_deadlines(statuses, limit=15),
        "",
    ]
    sections += ["5. " + render_batch_plan(plan), ""]

    pick = next(
        (
            s
            for s in statuses
            if s.stage == IDR_WINDOW_OPEN
            and s.eligibility.status == ELIGIBLE
            and any(
                e.factor in ("billed_charges", "public_payor_rates", "usual_customary")
                for e in s.claim.evidence
            )
        ),
        None,
    )
    if pick is not None:
        offer = build_offer(pick.claim, dataset.payers[pick.claim.payer_id], as_of, rules)
        sections += ["6. " + render_offer(offer, rules), ""]
        sections.append(
            f"   Write the full packet: idr packet {pick.case_id} --as-of {as_of.isoformat()}"
        )
        sections.append("")
    sections += [
        "7. " + render_dashboard(compute_dashboard(dataset, statuses, as_of, plan, rules)),
        "",
        rule_line(),
        "Try: idr screen | idr deadlines --risk OVERDUE | idr batch | idr dashboard "
        "--html dashboard.html",
        rule_line(),
    ]
    return wrap_text("\n".join(sections)) + "\n"
