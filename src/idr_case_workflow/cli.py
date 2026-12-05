"""Command-line interface: ``idr <command>``.

Only this module may use the real date, and only as the default for ``--as-of``.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from dataclasses import replace
from datetime import date
from pathlib import Path

from . import __version__
from .batching import render_batch_plan, suggest_batches
from .dashboard import compute_dashboard, render_dashboard, render_dashboard_html
from .data import load_dataset, save_csv, save_json
from .deadlines import RISKS, STAGES, evaluate, evaluate_case
from .demo import DEMO_AS_OF, run_demo
from .eligibility import ELIGIBLE, NEEDS_REVIEW, NOT_ELIGIBLE
from .generate import generate_dataset
from .llm import LLMRejected, LLMUnavailable, redraft
from .offers import build_offer, render_offer
from .packet import write_packet
from .reports import (
    render_deadlines,
    render_rules,
    render_screen,
    stage_and_risk_counts,
    wrap_text,
)
from .rules import DEFAULT_RULES


class CLIError(Exception):
    """A user-facing error; printed without a traceback."""


def _iso_date(text: str) -> date:
    try:
        return date.fromisoformat(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"expected YYYY-MM-DD, got {text!r}") from exc


def _build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--as-of",
        type=_iso_date,
        default=None,
        help="evaluate as of this date (YYYY-MM-DD); default: today",
    )
    common.add_argument(
        "--data",
        type=Path,
        default=None,
        help="dataset file (.json or .csv); default: bundled synthetic dataset",
    )

    parser = argparse.ArgumentParser(
        prog="idr",
        description="Federal No Surprises Act IDR case workflow on synthetic data. "
        "Learning tool; not legal advice.",
    )
    parser.add_argument("--version", action="version", version=f"idr {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    g = sub.add_parser("generate", help="write the seeded synthetic dataset")
    g.add_argument("--seed", type=int, default=42)
    g.add_argument(
        "--as-of",
        type=_iso_date,
        default=DEMO_AS_OF,
        help="date the scenario is built around (default 2026-12-04)",
    )
    g.add_argument(
        "--out",
        type=Path,
        default=Path("idr_dataset.json"),
        help="output file; .json or .csv (claims only)",
    )

    s = sub.add_parser("screen", parents=[common], help="eligibility screen")
    s.add_argument("--status", choices=[ELIGIBLE, NOT_ELIGIBLE, NEEDS_REVIEW])

    d = sub.add_parser("deadlines", parents=[common], help="stage, deadline and risk per case")
    d.add_argument("--stage", choices=STAGES)
    d.add_argument("--risk", choices=RISKS)

    sub.add_parser("batch", parents=[common], help="suggest batches and fee savings")

    o = sub.add_parser("offer", parents=[common], help="build an offer for one case")
    o.add_argument("case_id")
    o.add_argument(
        "--llm",
        action="store_true",
        help="redraft rationale wording with an OpenAI-compatible endpoint "
        "(optional; needs IDR_LLM_* environment variables)",
    )

    p = sub.add_parser("packet", parents=[common], help="write a case packet (Markdown)")
    p.add_argument("case_id")
    p.add_argument("--out-dir", type=Path, default=Path("packets"))
    p.add_argument("--html", action="store_true", help="also write an HTML copy")

    db = sub.add_parser("dashboard", parents=[common], help="portfolio dashboard")
    db.add_argument("--html", type=Path, default=None, help="also write a static HTML file")

    dm = sub.add_parser(
        "demo", parents=[common], help="run the whole story (default as-of 2026-12-04)"
    )
    dm.add_argument("--out", type=Path, default=None, help="also write the output to a file")

    sub.add_parser("rules", parents=[common], help="print the active rules profile and sources")
    return parser


def _context(args: argparse.Namespace):
    as_of = args.as_of or date.today()
    try:
        dataset = load_dataset(args.data)
    except (FileNotFoundError, ValueError, KeyError) as exc:
        raise CLIError(f"cannot load dataset: {exc}") from exc
    return dataset, as_of


def _run(args: argparse.Namespace) -> str:
    rules = DEFAULT_RULES
    if args.command == "generate":
        ds = generate_dataset(args.seed, args.as_of)
        suffix = args.out.suffix.lower()
        if suffix == ".csv":
            save_csv(ds, args.out)
        elif suffix == ".json":
            save_json(ds, args.out)
        else:
            raise CLIError("--out must end in .json or .csv")
        return f"Wrote {len(ds.claims)} synthetic claims to {args.out}"
    if args.command == "rules":
        as_of = args.as_of or date.today()
        return render_rules(rules) + (
            f"\n\n  Administrative fee for a dispute initiated on {as_of.isoformat()}: "
            f"${rules.fees.admin_fee(as_of)}"
        )
    if args.command == "demo":
        if args.as_of is None:
            args.as_of = DEMO_AS_OF
        dataset, as_of = _context(args)
        text = run_demo(dataset, as_of, rules)
        if args.out:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(text, encoding="utf-8", newline="\n")
        return text.rstrip("\n")

    dataset, as_of = _context(args)
    if args.command == "screen":
        return render_screen(evaluate(dataset, as_of, rules), args.status)
    if args.command == "deadlines":
        statuses = evaluate(dataset, as_of, rules)
        return (
            stage_and_risk_counts(statuses)
            + "\n\n"
            + render_deadlines(statuses, args.stage, args.risk)
        )
    if args.command == "batch":
        statuses = evaluate(dataset, as_of, rules)
        return render_batch_plan(suggest_batches(dataset, statuses, as_of, rules))
    if args.command == "dashboard":
        statuses = evaluate(dataset, as_of, rules)
        plan = suggest_batches(dataset, statuses, as_of, rules)
        data = compute_dashboard(dataset, statuses, as_of, plan, rules)
        text = render_dashboard(data)
        if args.html:
            args.html.write_text(render_dashboard_html(data), encoding="utf-8")
            text += f"\n\nWrote {args.html}"
        return text

    try:
        status = evaluate_case(dataset, args.case_id, as_of, rules)
    except KeyError as exc:
        raise CLIError(f"unknown case id {args.case_id!r}") from exc

    if args.command == "offer":
        claim = status.claim
        if claim.qpa is None:
            raise CLIError(f"{claim.case_id}: QPA is missing; cannot build an offer")
        offer = build_offer(claim, dataset.payers[claim.payer_id], as_of, rules)
        header = f"Eligibility: {status.eligibility.status}; stage {status.stage}\n"
        if args.llm:
            try:
                offer = replace(
                    offer,
                    rationale=redraft(offer.rationale),
                    rationale_source="llm redraft, checked",
                )
            except LLMUnavailable as exc:
                raise CLIError(str(exc)) from exc
            except LLMRejected as exc:
                header += f"LLM redraft rejected ({exc}); using the template rationale.\n"
            except OSError as exc:
                header += f"LLM endpoint error ({type(exc).__name__}); using the template.\n"
        return header + render_offer(offer, rules)

    # packet
    paths = write_packet(status, dataset, args.out_dir, args.html, rules)
    return "Wrote " + ", ".join(str(p) for p in paths)


def main(argv: Sequence[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        print(wrap_text(_run(args)))
    except CLIError as exc:
        print(f"idr: error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
