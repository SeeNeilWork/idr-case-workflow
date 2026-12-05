"""Case packet: one Markdown file (optionally HTML) per dispute."""

from __future__ import annotations

import html
import re
from datetime import date
from pathlib import Path

from .businessdays import fmt
from .data import SYNTHETIC_NOTICE
from .deadlines import CaseStatus
from .models import Dataset
from .offers import Offer, build_offer, usd
from .rules import DEFAULT_RULES, RulesProfile

CHECKLIST = (
    "Remittance advice or EOB showing the initial payment or denial and the QPA",
    "Copy of the open negotiation notice and proof of the date it was sent",
    "Record of open negotiation communications",
    "Evidence for each permitted factor cited in the rationale",
    "Offer stated in dollars and as a percent of QPA",
    "Proof of administrative fee payment",
    "Batch item list, if filed as a batch",
    "Government extension approval, if an extension was granted",
)


def _when(day: date | None, as_of: date) -> str:
    if day is None:
        return "-"
    if day < as_of:
        return "past"
    return "today" if day == as_of else "upcoming"


def timeline_rows(status: CaseStatus) -> list[tuple[str, str, str, str]]:
    """(step, date, who acts, past/today/upcoming) for the packet timeline."""
    c, t = status.claim, status.timeline
    as_of = status.as_of
    rows: list[tuple[str, date | None, str]] = []
    rows.append(("Initial payment or denial received", c.remit_received_date, "Payer"))
    if t.notice_window and t.notice_deadline:
        rows.append(("Open negotiation notice deadline (30 BD)", t.notice_deadline, "Provider"))
    if c.notice_sent_date:
        rows.append(("Open negotiation notice sent", c.notice_sent_date, "Provider"))
    if t.negotiation and t.initiation_window and t.initiation_deadline:
        rows.append(("Open negotiation period ends (30 BD)", t.negotiation.last, "Both parties"))
        rows.append(("IDR initiation window opens", t.initiation_window.first, "Initiating party"))
        rows.append(("IDR initiation window closes", t.initiation_deadline, "Initiating party"))
    if c.initiated_date and t.joint_selection and t.final_selection:
        rows.append(("IDR initiated", c.initiated_date, "Provider"))
        rows.append(
            (
                "Entity objection deadline / joint selection",
                t.joint_selection,
                "Non-initiating party",
            )
        )
        rows.append(
            (
                "Final selection after conflict attestation",
                t.final_selection,
                "IDR entity and Departments",
            )
        )
        rows.append(("Entity eligibility call (informational)", t.eligibility_call, "IDR entity"))
        rows.append(("Offers due (10 BD)", t.offers_due, "Both parties"))
        if c.offer_submitted_date:
            rows.append(("Offer submitted", c.offer_submitted_date, "Provider"))
        rows.append(("Decision due (30 BD)", t.decision_due, "IDR entity"))
    if c.determination:
        rows.append(("Determination issued", c.determination.determination_date, "IDR entity"))
        rows.append(("Payment or repayment due (30 CD)", t.payment_due, "Owing party"))
        if t.cooling_off:
            rows.append(
                (
                    f"Cooling-off ends ({t.cooling_off.rule})",
                    t.cooling_off.end,
                    "Initiating party may not refile",
                )
            )
    if c.settled_date:
        rows.append(("Settled in open negotiation", c.settled_date, "Both parties"))
    return [(step, fmt(day) if day else "-", who, _when(day, as_of)) for step, day, who in rows]


def render_packet(status: CaseStatus, dataset: Dataset, rules: RulesProfile = DEFAULT_RULES) -> str:
    c = status.claim
    as_of = status.as_of
    payer = dataset.payers[c.payer_id]
    state = dataset.states[c.state]
    p = dataset.provider
    out = [
        f"# IDR case packet: {c.case_id}",
        "",
        f"> **{SYNTHETIC_NOTICE}.** Fictional parties. Federal IDR process only, rules "
        f"simplified as researched on {rules.researched_on.isoformat()}. As of {fmt(as_of)}.",
        "",
        "## Parties",
        "",
        "| Role | Name | Identifiers |",
        "| --- | --- | --- |",
        f"| Provider (initiating party) | {p.name} | NPI {p.npi}, TIN {p.tin} |",
        f"| Payer | {payer.name} | {payer.plan_type.replace('_', ' ')}, plan {c.plan_id}"
        + (f", TPA {payer.tpa}" if payer.tpa else "")
        + " |",
        "",
        "## Claim facts",
        "",
        "| Field | Value |",
        "| --- | --- |",
        f"| Claim / patient / encounter | {c.claim_id} / {c.patient_id} / {c.encounter_id} |",
        f"| Date of service | {fmt(c.date_of_service)} |",
        f"| State | {state.name} |",
        f"| Service type | {c.service_type.replace('_', ' ')} |",
        f"| Service code (modifiers; add-ons) | {c.service_code} "
        f"({', '.join(c.modifiers) or 'none'}; {', '.join(c.add_on_codes) or 'none'}) |",
        f"| Initial payment | {usd(c.paid)} |",
        f"| Patient cost sharing | {usd(c.patient_cost_share)} |",
        f"| QPA (payer-reported) | {usd(c.qpa) if c.qpa is not None else 'MISSING'} |",
        f"| Billed (internal reference only, not usable) | {usd(c.billed)} |",
        "",
        f"## Eligibility: {status.eligibility.status}",
        "",
    ]
    out += [f"- {r.render()}" for r in status.eligibility.reasons]
    out += [
        "",
        "## Deadline timeline",
        "",
        f"Current stage: **{status.stage}**. Deadline: "
        f"{fmt(status.deadline) if status.deadline else 'none'} ({status.days_left_label}). "
        f"Risk: **{status.risk}**.",
        "",
        f"Next action: {status.next_action}",
        "",
    ]
    if status.timeline.extension_note:
        out += [f"**{status.timeline.extension_note}**", ""]
    out += ["| Step | Date | Who acts | When |", "| --- | --- | --- | --- |"]
    out += [f"| {a} | {b} | {w} | {x} |" for a, b, w, x in timeline_rows(status)]
    out.append("")

    offer: Offer | None = None
    if c.qpa is not None:
        offer = build_offer(c, payer, as_of, rules)
    out += ["## Offer", ""]
    if offer is None:
        out += ["Cannot build an offer: the QPA is missing. Request it from the payer.", ""]
    else:
        out += [
            f"- Offer: **{usd(offer.amount)} = {offer.pct_of_qpa}% of QPA** "
            f"(target {offer.target_multiple}x QPA is ILLUSTRATIVE, not a recommendation)",
            f"- Gap to amount already paid: {usd(offer.gap_to_paid)}",
            f"- Dollars at stake vs assumed payer offer: {usd(offer.dollars_at_stake)}",
            "",
            "## Rationale draft (permitted factors and QPA only)",
            "",
        ]
        out += [line for line in offer.rationale.splitlines()]
        out += ["", "## Not usable (kept out of the rationale)", ""]
        if offer.not_usable:
            out += [
                f"- [{nu.item.factor}] {nu.item.text} -- {nu.reason}" for nu in offer.not_usable
            ]
        else:
            out.append("- None.")
        out += [
            "",
            "## Fee estimate",
            "",
            f"- Filing: {offer.fees.filing} ({rules.fees.label})",
            f"- Administrative fee: {usd(offer.fees.admin_fee)} (not refunded)",
            f"- IDR entity fee (assumed midpoint): {usd(offer.fees.entity_fee)} "
            "(returned to the winner)",
            f"- Break-even: {offer.break_even_note}",
            "",
        ]
    out += ["## Attachments checklist", ""]
    out += [f"- [ ] {item}" for item in CHECKLIST]
    out.append("")
    return "\n".join(out)


def markdown_to_html(md: str, title: str) -> str:
    """Tiny converter for the packet's own Markdown (headings, lists, tables, quotes)."""

    def inline(text: str) -> str:
        text = html.escape(text)
        return re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", text)

    body: list[str] = []
    in_list = False
    for line in md.splitlines():
        if line.startswith("- ") and not in_list:
            body.append("<ul>")
            in_list = True
        elif not line.startswith("- ") and in_list:
            body.append("</ul>")
            in_list = False
        if line.startswith("## "):
            body.append(f"<h2>{inline(line[3:])}</h2>")
        elif line.startswith("# "):
            body.append(f"<h1>{inline(line[2:])}</h1>")
        elif line.startswith("> "):
            body.append(f"<p class='banner'>{inline(line[2:])}</p>")
        elif line.startswith("- [ ] "):
            body.append(f"<li>&#9744; {inline(line[6:])}</li>")
        elif line.startswith("- "):
            body.append(f"<li>{inline(line[2:])}</li>")
        elif line.startswith("| --- "):
            continue
        elif line.startswith("| "):
            cells = [inline(x.strip()) for x in line.strip("|").split("|")]
            body.append("<tr>" + "".join(f"<td>{x}</td>" for x in cells) + "</tr>")
        elif line.strip():
            body.append(f"<p>{inline(line)}</p>")
    if in_list:
        body.append("</ul>")
    joined = "\n".join(body)
    joined = re.sub(r"((?:<tr>.*</tr>\n?)+)", r"<table>\n\1</table>\n", joined)
    css = (
        "body{font-family:system-ui,sans-serif;margin:2rem;max-width:960px;color:#1d2433}"
        "table{border-collapse:collapse}td{border:1px solid #c8ccd4;padding:.25rem .5rem}"
        ".banner{background:#fff4ce;border:1px solid #e0c060;padding:.6rem}"
    )
    return (
        "<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'>"
        f"<title>{html.escape(title)}</title><style>{css}</style></head><body>\n"
        f"{joined}\n</body></html>\n"
    )


def write_packet(
    status: CaseStatus,
    dataset: Dataset,
    out_dir: Path,
    as_html: bool = False,
    rules: RulesProfile = DEFAULT_RULES,
) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    md = render_packet(status, dataset, rules)
    md_path = out_dir / f"{status.case_id}.md"
    md_path.write_text(md, encoding="utf-8")
    written = [md_path]
    if as_html:
        html_path = out_dir / f"{status.case_id}.html"
        html_path.write_text(
            markdown_to_html(md, f"IDR case packet {status.case_id}"), encoding="utf-8"
        )
        written.append(html_path)
    return written
