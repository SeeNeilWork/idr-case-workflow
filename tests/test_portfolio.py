"""Bundled dataset, dashboard totals, CLI commands and the golden demo output."""

from collections import Counter
from decimal import Decimal
from pathlib import Path

import pytest

from idr_case_workflow import cli
from idr_case_workflow.batching import suggest_batches
from idr_case_workflow.dashboard import compute_dashboard, render_dashboard_html
from idr_case_workflow.data import dumps_json, load_csv, load_dataset
from idr_case_workflow.deadlines import RISKS, STAGES, evaluate
from idr_case_workflow.demo import run_demo
from idr_case_workflow.eligibility import NOT_ELIGIBLE
from idr_case_workflow.generate import DEMO_AS_OF, generate_dataset
from idr_case_workflow.offers import build_offer

ROOT = Path(__file__).resolve().parents[1]
DATA_FILE = ROOT / "src" / "idr_case_workflow" / "data" / "default_dataset.json"


@pytest.fixture(scope="module")
def bundled():
    ds = load_dataset()
    return ds, evaluate(ds, DEMO_AS_OF)


def test_generator_is_deterministic_and_matches_bundled_file():
    a, b = generate_dataset(42, DEMO_AS_OF), generate_dataset(42, DEMO_AS_OF)
    assert dumps_json(a) == dumps_json(b)
    assert dumps_json(a) == DATA_FILE.read_text(encoding="utf-8")
    assert dumps_json(generate_dataset(7, DEMO_AS_OF)) != dumps_json(a)


def test_bundled_dataset_covers_every_stage_and_risk(bundled):
    ds, statuses = bundled
    assert len(ds.claims) == 200
    stages = Counter(s.stage for s in statuses)
    risks = Counter(s.risk for s in statuses)
    assert set(stages) == set(STAGES)
    assert set(risks) == set(RISKS)
    assert stages["COOLING_OFF"] >= 3
    not_eligible_rules = {
        r.rule for s in statuses for r in s.eligibility.reasons if r.outcome == NOT_ELIGIBLE
    }
    assert len(not_eligible_rules) >= 6


def test_bundled_dataset_is_obviously_fake(bundled):
    ds, _ = bundled
    assert ds.provider.npi.startswith("9999")
    assert all(c.patient_id.startswith("PT-") for c in ds.claims)


def test_dashboard_totals_match_dataset(bundled):
    ds, statuses = bundled
    plan = suggest_batches(ds, statuses, DEMO_AS_OF)
    data = compute_dashboard(ds, statuses, DEMO_AS_OF, plan)
    assert sum(n for _, n in data.stage_counts) == len(ds.claims)
    assert sum(n for _, n in data.risk_counts) == len(ds.claims)
    open_ = [s for s in statuses if s.is_open_dispute]
    assert data.open_disputes == len(open_)
    with_qpa = [s.claim for s in open_ if s.claim.qpa is not None]
    expected_qpa = sum(
        (max(c.qpa - c.paid - c.patient_cost_share, Decimal(0)) for c in with_qpa), Decimal(0)
    )
    assert data.qpa_based == expected_qpa
    expected_offer = sum(
        (build_offer(c, ds.payers[c.payer_id], DEMO_AS_OF).gap_to_paid for c in with_qpa),
        Decimal(0),
    )
    assert data.offer_based == expected_offer
    assert data.fees_as_singles == Decimal("535.00") * len(with_qpa)
    assert data.fees_after_batching == data.fees_as_singles - plan.total_savings
    assert len(data.overdue) == sum(1 for s in statuses if s.risk == "OVERDUE")
    totals = [p.offer_based for p in data.top_payers]
    assert totals == sorted(totals, reverse=True)


def test_dashboard_html_is_self_contained(bundled):
    ds, statuses = bundled
    html = render_dashboard_html(compute_dashboard(ds, statuses, DEMO_AS_OF))
    assert html.startswith("<!DOCTYPE html>")
    assert "<script" not in html.lower()
    assert "http://" not in html and "https://" not in html
    assert "SYNTHETIC" in html


def test_golden_demo_output():
    expected = (ROOT / "docs" / "demo-output.txt").read_text(encoding="utf-8")
    actual = run_demo(load_dataset(), DEMO_AS_OF)
    assert actual == expected
    assert max(len(line) for line in actual.splitlines()) <= 100


ARGS = ["--as-of", "2026-12-04"]


@pytest.mark.parametrize(
    ("argv", "needle"),
    [
        (["screen", *ARGS, "--status", "NOT ELIGIBLE"], "NOT ELIGIBLE"),
        (["deadlines", *ARGS, "--risk", "OVERDUE"], "OVERDUE"),
        (["deadlines", *ARGS, "--stage", "COOLING_OFF"], "COOLING_OFF"),
        (["batch", *ARGS], "SUGGESTED BATCHES"),
        (["offer", "IDR-0005", *ARGS], "% of QPA"),
        (["dashboard", *ARGS], "PORTFOLIO DASHBOARD"),
        (["rules", *ARGS], "https://www.ecfr.gov/current/title-45/section-149.510"),
        (["demo"], "IDR CASE WORKFLOW DEMO"),
    ],
)
def test_cli_commands(argv, needle, capsys):
    assert cli.main(argv) == 0
    assert needle in capsys.readouterr().out


def test_cli_rules_shows_profile(capsys):
    cli.main(["rules", *ARGS])
    out = capsys.readouterr().out
    assert "researched_on" in out or "2026-12-04" in out
    assert "selection_anchor" in out


def test_cli_generate_json_and_csv_round_trip(tmp_path, capsys):
    json_path, csv_path = tmp_path / "ds.json", tmp_path / "ds.csv"
    assert cli.main(["generate", "--seed", "42", "--out", str(json_path)]) == 0
    assert cli.main(["generate", "--seed", "42", "--out", str(csv_path)]) == 0
    assert "Wrote 200 synthetic claims" in capsys.readouterr().out
    assert load_dataset(json_path).claims == load_dataset().claims
    assert load_csv(csv_path).claims == load_dataset().claims
    assert cli.main(["screen", "--data", str(csv_path), *ARGS]) == 0


def test_cli_packet_markdown_and_html(tmp_path, capsys):
    assert cli.main(["packet", "IDR-0005", *ARGS, "--out-dir", str(tmp_path), "--html"]) == 0
    md = (tmp_path / "IDR-0005.md").read_text(encoding="utf-8")
    html = (tmp_path / "IDR-0005.html").read_text(encoding="utf-8")
    assert "SYNTHETIC DEMO DATA, NOT LEGAL ADVICE" in md
    for section in ("Eligibility", "Timeline", "Offer", "Not usable", "Checklist"):
        assert section.lower() in md.lower()
    assert "% of QPA" in md
    assert "<script" not in html.lower()


def test_cli_packet_for_ineligible_and_missing_qpa(bundled, tmp_path, capsys):
    _, statuses = bundled
    picks = [
        next(s for s in statuses if s.stage == "INELIGIBLE"),
        next(s for s in statuses if s.claim.qpa is None),
        next(s for s in statuses if s.stage == "COOLING_OFF"),
    ]
    for s in picks:
        assert cli.main(["packet", s.case_id, *ARGS, "--out-dir", str(tmp_path)]) == 0
        assert (tmp_path / f"{s.case_id}.md").exists()


def test_cli_dashboard_html(tmp_path, capsys):
    out = tmp_path / "dash.html"
    assert cli.main(["dashboard", *ARGS, "--html", str(out)]) == 0
    assert out.read_text(encoding="utf-8").startswith("<!DOCTYPE html>")


def test_cli_demo_out_file(tmp_path, capsys):
    out = tmp_path / "demo.txt"
    assert cli.main(["demo", "--out", str(out)]) == 0
    assert out.read_text(encoding="utf-8") == (ROOT / "docs" / "demo-output.txt").read_text(
        encoding="utf-8"
    )


@pytest.mark.parametrize(
    ("argv", "message"),
    [
        (["offer", "IDR-9999", *ARGS], "unknown case id"),
        (["screen", "--data", "missing.json", *ARGS], "cannot load dataset"),
        (["generate", "--out", "x.txt"], "--out must end in .json or .csv"),
    ],
)
def test_cli_clear_errors(argv, message, capsys, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert cli.main(argv) == 2
    assert message in capsys.readouterr().err


def test_cli_offer_without_qpa_is_an_error(bundled, capsys):
    _, statuses = bundled
    case = next(s for s in statuses if s.claim.qpa is None).case_id
    assert cli.main(["offer", case, *ARGS]) == 2
    assert "QPA is missing" in capsys.readouterr().err


def test_cli_bad_date_exits(capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main(["screen", "--as-of", "12/04/2026"])
    assert exc.value.code == 2
    assert "expected YYYY-MM-DD" in capsys.readouterr().err
