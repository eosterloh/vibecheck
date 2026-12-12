from __future__ import annotations

import os
from pathlib import Path

from rich.console import Console

from evalcore.models import CaseDelta, GateResult, MetricVerdict
from evalcore.report import (
    badge_markdown,
    grade_line,
    headline,
    letter_grade,
    print_gate,
    render_json,
    render_markdown,
)

GOLDEN = Path(__file__).parent / "golden" / "report"


def sample_gate() -> GateResult:
    return GateResult(
        verdict="fail",
        decider="stats",
        stats_verdict="fail",
        suite_name="parcelpath-docs",
        base_runs=3,
        pr_runs=1,
        reasoning="1 gated regression: faithfulness",
        metrics=[
            MetricVerdict(
                metric="faithfulness",
                gated=True,
                verdict="fail",
                base_mean=0.981,
                pr_mean=0.702,
                delta=-0.279,
                ci_low=-0.352,
                ci_high=-0.207,
                noise_floor=0.011,
                threshold=0.03,
                n_cases=36,
                reasoning="Δ −0.279 (95% CI −0.352…−0.207) beyond threshold 0.030 (noise floor 0.011)",
                cited_cases=[CaseDelta(case_id="refund-window-annual", base=1.0, pr=0.5, delta=-0.5)],
            ),
            MetricVerdict(
                metric="correctness",
                gated=True,
                verdict="pass",
                base_mean=0.874,
                pr_mean=0.869,
                delta=-0.005,
                ci_low=-0.021,
                ci_high=0.012,
                noise_floor=0.014,
                threshold=0.03,
                n_cases=36,
            ),
            MetricVerdict(
                metric="refusal",
                gated=True,
                verdict="pass",
                improved=True,
                base_mean=0.9,
                pr_mean=0.975,
                delta=0.075,
                ci_low=0.025,
                ci_high=0.125,
                noise_floor=0.0,
                threshold=0.03,
                n_cases=40,
            ),
            MetricVerdict(
                metric="latency",
                gated=False,
                verdict="warn",
                base_mean=58.0,
                pr_mean=561.0,
                delta=503.0,
                ci_low=9.1,
                ci_high=10.4,
                noise_floor=0.0,
                threshold=200.0,
                n_cases=40,
                reasoning="p95 +867% (+503 ms) (warn-only metric)",
                cited_cases=[CaseDelta(case_id="api-rate-limit", base=41.0, pr=562.0, delta=521.0)],
            ),
        ],
        notes=["jev unavailable (OPENROUTER_API_KEY not set): the stats rule decided"],
    )


def test_markdown_snapshot() -> None:
    md = render_markdown(sample_gate())
    golden = GOLDEN / "scorecard_fail.md"
    if os.environ.get("UPDATE_GOLDEN") == "1" or not golden.exists():
        golden.parent.mkdir(parents=True, exist_ok=True)
        golden.write_text(md)
    assert md == golden.read_text()


def test_headline_and_json() -> None:
    gate = sample_gate()
    assert headline(gate) == "FAIL — 1 real regression: faithfulness"
    assert '"verdict": "fail"' in render_json(gate)
    passing = gate.model_copy(update={"verdict": "pass", "metrics": gate.metrics[1:3]})
    assert headline(passing) == "PASS — no real regressions"


def test_terminal_render_smoke() -> None:
    # Rich ignores width on TERM=dumb unless height is set too.
    console = Console(record=True, width=140, height=40)
    print_gate(console, sample_gate())
    text = console.export_text()
    assert "FAIL · real regression" in text
    assert "warn (warn-only)" in text
    assert "pass · improved" in text
    assert "gated: faithfulness" in text


def test_letter_grade_and_badge() -> None:
    failing = sample_gate()
    assert letter_grade(failing) == "F"
    assert grade_line(failing) == "**Grade F.** Real regression."
    assert grade_line(failing, "calm").startswith("**Grade F.**")
    assert "eval-fail-red" in badge_markdown(failing)
    passing = failing.model_copy(update={"verdict": "pass", "infra": False, "metrics": []})
    assert letter_grade(passing) == "B"
    infra = failing.model_copy(update={"infra": True, "verdict": "warn"})
    assert letter_grade(infra) == "I"
    assert "not a pass" in grade_line(infra)


def test_terminal_render_fits_80_columns() -> None:
    console = Console(record=True, width=80, height=40)
    print_gate(console, sample_gate())
    table = console.export_text().split("FAIL —")[0]
    assert all(len(line) <= 80 for line in table.splitlines())
    for value in ("faithfulness", "0.981", "0.702", "−0.279", "−0.35…−0.21", "0.011", "58 ms", "561 ms"):
        assert value in table


def test_fail_verdict_omits_borderline_warning_footnote() -> None:
    gate = sample_gate().model_copy(update={"borderline": True, "pr_runs": 2})
    md = render_markdown(gate)
    assert "reported as a warning" not in md
    warn_gate = gate.model_copy(update={"verdict": "warn"})
    assert "reported as a warning" in render_markdown(warn_gate)
