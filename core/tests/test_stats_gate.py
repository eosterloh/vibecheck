from __future__ import annotations

import math

import pytest

from evalcore.models import CaseResult, GateConfig, Response, RunResult, Score
from evalcore.stats import StatsGate, noise_stats, paired_bootstrap_ci, worst_verdict


def make_run(
    scores: dict[str, list[float]],
    *,
    latency: list[float] | None = None,
    samples: dict[str, list[list[float]]] | None = None,
    suite_hash: str = "h1",
    suite_name: str = "suite",
    run_id: str = "run",
    errors: set[int] | None = None,
    judge_model: str = "offline",
    judge: str = "deterministic",
    judge_errors: dict[int, dict[str, str]] | None = None,
) -> RunResult:
    """CaseResult helper. ``scores`` is metric -> per-case values (case ids c0, c1, …)."""
    bad = errors or set()
    n = max((len(v) for v in scores.values()), default=0)
    if latency is not None:
        n = max(n, len(latency))
    cases: list[CaseResult] = []
    for i in range(n):
        scored: dict[str, Score] = {}
        for metric, values in scores.items():
            if i >= len(values):
                continue
            samp = samples[metric][i] if samples and metric in samples else [values[i], values[i]]
            scored[metric] = Score(value=values[i], samples=samp, judge=judge)
        lat = 40.0 if latency is None else latency[i]
        cases.append(
            CaseResult(
                case_id=f"c{i}",
                response=Response(answer="a", latency_ms=lat, error="err" if i in bad else None),
                scores=scored,
                judge_errors=(judge_errors or {}).get(i, {}),
            )
        )
    return RunResult(
        run_id=run_id,
        suite_name=suite_name,
        suite_hash=suite_hash,
        target="http://example",
        judge_model=judge_model,
        cases=cases,
    )


def _baseline(scores: dict[str, list[float]], **kw: object) -> list[RunResult]:
    return [make_run(scores, run_id=f"b{i}", **kw) for i in range(3)]  # type: ignore[arg-type]


def _cfg(**kw: object) -> GateConfig:
    base = {"bootstrap": 800}
    base.update(kw)
    return GateConfig(**base)  # type: ignore[arg-type]


def test_worst_verdict_orders_fail_above_warn_above_pass() -> None:
    assert worst_verdict([]) == "pass"
    assert worst_verdict(["pass", "pass"]) == "pass"
    assert worst_verdict(["pass", "warn"]) == "warn"
    assert worst_verdict(["warn", "fail", "pass"]) == "fail"


def test_fail_when_drop_exceeds_threshold_and_ci_is_negative() -> None:
    base_vals = [1.0] * 7
    pr_vals = [0.5, 0.9, 0.6, 0.8, 0.7, 0.95, 0.85]
    result = StatsGate().decide(
        _baseline({"faithfulness": base_vals}),
        [make_run({"faithfulness": pr_vals}, run_id="p")],
        _cfg(),
        metrics=["faithfulness"],
    )
    mv = result.metrics[0]
    assert mv.verdict == "fail"
    assert mv.gated and not mv.improved and not mv.borderline
    assert mv.delta < -mv.threshold and mv.ci_high < 0
    assert "beyond threshold" in mv.reasoning
    assert [c.case_id for c in mv.cited_cases] == ["c0", "c2", "c4", "c3", "c6"]
    assert [c.delta for c in mv.cited_cases] == pytest.approx([-0.5, -0.4, -0.3, -0.2, -0.15])
    assert result.verdict == result.stats_verdict == "fail"
    assert result.decider == "stats"
    assert result.reasoning == "1 gated regression: faithfulness"
    assert result.base_runs == 3 and result.pr_runs == 1


def test_warn_when_ci_is_below_zero_but_effect_is_small() -> None:
    vals = [0.8] * 20
    pr = [0.79] * 20
    result = StatsGate().decide(_baseline({"faithfulness": vals}), [make_run({"faithfulness": pr})], _cfg())
    mv = next(m for m in result.metrics if m.metric == "faithfulness")
    assert mv.verdict == "warn"
    assert mv.ci_high < 0
    assert mv.delta > -mv.threshold
    assert "below zero within threshold" in mv.reasoning
    assert mv.cited_cases and all(c.delta < 0 for c in mv.cited_cases)


def test_ci_crossing_zero_is_not_a_warn() -> None:
    # A point estimate below min_effect whose CI includes zero used to warn. On binary
    # no-op suites that rule fired about a quarter of the time, so it is a pass.
    # The interval still counts as borderline when it reaches the fail threshold, and
    # `check` can rerun before deciding.
    deltas = [-0.30] * 8 + [0.08] * 16
    base = [0.8] * 24
    pr = [0.8 + d for d in deltas]
    result = StatsGate().decide(
        _baseline({"faithfulness": base}),
        [make_run({"faithfulness": pr})],
        _cfg(gated=["faithfulness"]),
        metrics=["faithfulness"],
    )
    mv = result.metrics[0]
    assert mv.verdict == "pass" and mv.borderline
    assert mv.ci_low < 0 < mv.ci_high
    assert mv.delta < -0.03
    assert mv.ci_low < -mv.threshold < mv.ci_high
    assert "within threshold" in mv.reasoning
    assert result.borderline is True
    assert result.verdict == "pass"


def test_pass_within_noise_and_improved() -> None:
    flat = (
        StatsGate()
        .decide(
            _baseline({"faithfulness": [0.8] * 12}),
            [make_run({"faithfulness": [0.8] * 12})],
            _cfg(),
            metrics=["faithfulness"],
        )
        .metrics[0]
    )
    assert flat.verdict == "pass" and not flat.improved and not flat.borderline
    assert flat.delta == 0.0 and flat.ci_low == flat.ci_high == 0.0
    assert flat.cited_cases == []
    assert "within threshold" in flat.reasoning

    up = (
        StatsGate()
        .decide(
            _baseline({"faithfulness": [0.4] * 12}),
            [make_run({"faithfulness": [0.9, 0.5, 0.8, 0.45, 0.7, 0.6, 0.85, 0.55, 0.75, 0.65, 0.72, 0.58]})],
            _cfg(),
            metrics=["faithfulness"],
        )
        .metrics[0]
    )
    assert up.verdict == "pass" and up.improved
    assert up.delta > up.threshold and up.ci_low > 0
    assert "improved beyond threshold" in up.reasoning
    assert [c.case_id for c in up.cited_cases] == ["c0", "c6", "c2", "c8", "c10"]
    assert all(c.delta > 0 for c in up.cited_cases)


def test_non_gated_fail_is_downgraded_and_borderline_ignored() -> None:
    deltas = [-0.30] * 8 + [0.08] * 16
    base = [0.8] * len(deltas)
    pr = [0.8 + d for d in deltas]
    dropped = [0.4] * 20
    scores_b = {"faithfulness": base, "context_recall": [0.9] * 20}
    scores_p = {"faithfulness": pr, "context_recall": dropped}
    warn_only = StatsGate().decide(
        _baseline(scores_b), [make_run(scores_p)], _cfg(), metrics=["context_recall"]
    )
    mv = warn_only.metrics[0]
    assert mv.gated is False and mv.verdict == "warn" and mv.borderline is False
    assert "(warn-only metric)" in mv.reasoning
    assert warn_only.borderline is False
    assert warn_only.verdict == "warn"
    assert warn_only.reasoning == "no real regressions (1 metric within noise)"

    gated = (
        StatsGate()
        .decide(
            _baseline({"context_recall": [0.9] * 20}),
            [make_run({"context_recall": dropped})],
            _cfg(gated=["context_recall"]),
            metrics=["context_recall"],
        )
        .metrics[0]
    )
    assert gated.verdict == "fail" and "(warn-only metric)" not in gated.reasoning

    mixed = StatsGate().decide(
        _baseline(scores_b),
        [make_run(scores_p)],
        _cfg(gated=["faithfulness"]),
        metrics=["faithfulness", "context_recall"],
    )
    by = {m.metric: m for m in mixed.metrics}
    assert by["faithfulness"].borderline and by["context_recall"].borderline is False
    assert mixed.borderline is True


def test_two_gated_regressions_are_named_in_input_order() -> None:
    low = [0.4] * 10
    high = [0.9] * 10
    scores = {"correctness": high, "faithfulness": high, "refusal": high}
    pr = {"correctness": high, "faithfulness": low, "refusal": low}
    result = StatsGate().decide(
        _baseline(scores), [make_run(pr)], _cfg(), metrics=["correctness", "faithfulness", "refusal"]
    )
    assert [m.verdict for m in result.metrics] == ["pass", "fail", "fail"]
    assert result.reasoning == "2 gated regressions: faithfulness, refusal"
    assert result.verdict == "fail"


def test_noise_floor_hand_computed_and_judge_sd() -> None:
    runs = [
        make_run({"faithfulness": [0.4, 0.6]}, run_id="b1"),
        make_run({"faithfulness": [0.6, 0.8]}, run_id="b2"),
        make_run({"faithfulness": [0.5, 0.7]}, run_id="b3"),
    ]
    stats = noise_stats(runs, "faithfulness")
    assert stats.run_means == pytest.approx([0.5, 0.7, 0.6])
    assert stats.run_sd == pytest.approx(0.1)
    assert stats.judge_sd == pytest.approx(0.0)
    assert stats.sigma == pytest.approx(0.1)
    assert stats.floor == pytest.approx(0.2)

    only = noise_stats(runs, "faithfulness", case_ids=["c0"])
    assert only.run_means == pytest.approx([0.4, 0.6, 0.5])
    assert noise_stats(runs[:1], "faithfulness").run_sd == 0.0

    gap = 0.2 * math.sqrt(2.0)
    noisy = [
        make_run(
            {"faithfulness": [0.5, 0.5, 0.5, 0.5]},
            samples={"faithfulness": [[0.0, gap]] * 4},
            run_id=f"b{i}",
        )
        for i in range(3)
    ]
    judged = noise_stats(noisy, "faithfulness")
    assert judged.run_sd == pytest.approx(0.0)
    assert judged.judge_sd == pytest.approx(0.2 / math.sqrt(4))
    assert judged.sigma == pytest.approx(judged.judge_sd)
    assert judged.floor == pytest.approx(2 * judged.judge_sd)

    both = [
        make_run({"faithfulness": vals}, samples={"faithfulness": [[0.0, gap], [0.0, gap]]}, run_id=f"b{i}")
        for i, vals in enumerate([[0.4, 0.6], [0.6, 0.8], [0.5, 0.7]])
    ]
    combined = noise_stats(both, "faithfulness")
    assert combined.run_sd == pytest.approx(0.1)
    assert combined.judge_sd == pytest.approx(0.2 / math.sqrt(2))
    assert combined.sigma == pytest.approx(math.hypot(combined.run_sd, combined.judge_sd))
    assert combined.floor == pytest.approx(2 * combined.sigma)


def test_noise_floor_raises_threshold_above_min_effect() -> None:
    # Run means 0.40, 0.60, 0.80 -> sd 0.20, floor 0.40. Δ = −0.10 would fail at min_effect alone.
    runs = _baseline({"faithfulness": [0.4] * 8})
    runs[1] = make_run({"faithfulness": [0.6] * 8}, run_id="b1")
    runs[2] = make_run({"faithfulness": [0.8] * 8}, run_id="b2")
    result = StatsGate().decide(
        runs, [make_run({"faithfulness": [0.5] * 8})], _cfg(), metrics=["faithfulness"]
    )
    mv = result.metrics[0]
    assert mv.noise_floor == pytest.approx(0.4)
    assert mv.threshold == pytest.approx(0.4)
    assert mv.delta == pytest.approx(-0.1)
    assert mv.ci_high < 0
    assert mv.verdict == "warn"


def test_bonferroni_widens_ci_against_a_single_metric() -> None:
    deltas = [-0.30] * 8 + [0.08] * 16
    base = [0.8] * len(deltas)
    pr = [0.8 + d for d in deltas]
    scores_b = {m: base for m in ("faithfulness", "correctness", "refusal")}
    scores_p = {m: pr for m in scores_b}
    metrics = ["faithfulness", "correctness", "refusal"]
    narrow = StatsGate().decide(
        _baseline(scores_b), [make_run(scores_p)], _cfg(gated=["faithfulness"]), metrics=metrics, seed=0
    )
    wide = StatsGate().decide(
        _baseline(scores_b),
        [make_run(scores_p)],
        _cfg(gated=metrics),
        metrics=metrics,
        seed=0,
    )
    nf = next(m for m in narrow.metrics if m.metric == "faithfulness")
    wf = next(m for m in wide.metrics if m.metric == "faithfulness")
    assert wf.ci_low < nf.ci_low and wf.ci_high > nf.ci_high
    assert "α=0.050" in nf.reasoning and "α=0.017" in wf.reasoning
    lo, hi = paired_bootstrap_ci(deltas, n_boot=800, alpha=0.05 / 3, seed=0)
    assert (wf.ci_low, wf.ci_high) == pytest.approx((lo, hi))
    again = StatsGate().decide(
        _baseline(scores_b), [make_run(scores_p)], _cfg(gated=metrics), metrics=metrics, seed=0
    )
    assert again == wide


def test_latency_spike_warns_unless_gated_and_jitter_passes() -> None:
    base = _baseline({"faithfulness": [0.9] * 8}, latency=[40.0] * 8)
    pr = [make_run({"faithfulness": [0.9] * 8}, latency=[540.0] * 8, run_id="p")]
    warned = StatsGate().decide(base, pr, _cfg(), metrics=["latency"])
    mv = warned.metrics[0]
    assert mv.verdict == "warn" and not mv.gated
    assert mv.reasoning == "p95 +1250% (+500 ms) (warn-only metric)"
    assert mv.base_mean == pytest.approx(40.0)
    assert mv.pr_mean == pytest.approx(540.0)
    assert mv.delta == pytest.approx(500.0)
    assert mv.ci_low == pytest.approx(13.5) and mv.ci_high == pytest.approx(13.5)
    assert mv.noise_floor == 0.0 and mv.threshold == 200.0
    assert mv.extra["pct_change"] == pytest.approx(12.5)
    assert mv.extra["p50_base"] == pytest.approx(40.0) and mv.extra["p95_pr"] == pytest.approx(540.0)
    assert len(mv.cited_cases) == 5 and all(c.delta == pytest.approx(500.0) for c in mv.cited_cases)
    assert warned.verdict == "warn"

    failed = StatsGate().decide(base, pr, _cfg(gated=["latency"]), metrics=["latency"])
    assert failed.metrics[0].verdict == "fail"
    assert failed.metrics[0].reasoning == "p95 +1250% (+500 ms)"
    assert failed.verdict == "fail"
    assert "(warn-only metric)" not in failed.metrics[0].reasoning

    jitter_b = [38, 40, 42, 39, 41, 40, 37, 43]
    jitter_p = [39, 41, 40, 42, 38, 41, 40, 44]
    jitter = (
        StatsGate()
        .decide(
            _baseline({"faithfulness": [0.9] * 8}, latency=[float(x) for x in jitter_b]),
            [make_run({"faithfulness": [0.9] * 8}, latency=[float(x) for x in jitter_p])],
            _cfg(),
            metrics=["latency"],
        )
        .metrics[0]
    )
    assert jitter.verdict == "pass" and not jitter.improved
    assert "within limits" in jitter.reasoning

    faster = (
        StatsGate()
        .decide(
            _baseline({"faithfulness": [0.9] * 8}, latency=[400.0] * 8),
            [make_run({"faithfulness": [0.9] * 8}, latency=[100.0] * 8)],
            _cfg(gated=["latency"]),
            metrics=["latency"],
        )
        .metrics[0]
    )
    assert faster.verdict == "pass" and faster.improved
    assert faster.ci_high < 1
    assert "improved" in faster.reasoning


def test_insufficient_cases_do_not_pass_a_large_drop() -> None:
    result = StatsGate().decide(
        _baseline({"faithfulness": [0.9] * 4}, latency=[40.0] * 4),
        [make_run({"faithfulness": [0.1] * 4}, latency=[900.0] * 4)],
        _cfg(),
    )
    by = {m.metric: m for m in result.metrics}
    assert by["faithfulness"].verdict == "warn"
    assert "insufficient paired cases (n=4)" in by["faithfulness"].reasoning
    assert "not a pass" in by["faithfulness"].reasoning
    assert by["latency"].verdict == "warn"
    assert "insufficient paired cases (n=4)" in by["latency"].reasoning
    assert result.verdict == "warn"
    assert result.infra is False
    assert result.borderline is False

    stable = (
        StatsGate()
        .decide(
            _baseline({"faithfulness": [0.9] * 4}),
            [make_run({"faithfulness": [0.9] * 4})],
            _cfg(),
            metrics=["faithfulness"],
        )
        .metrics[0]
    )
    assert stable.verdict == "pass"
    assert stable.reasoning == "insufficient paired cases (n=4)"


def test_suite_hash_note_and_metric_order() -> None:
    base = _baseline({"refusal": [0.5] * 6, "faithfulness": [0.5] * 6})
    pr = make_run({"refusal": [0.5] * 6, "faithfulness": [0.5] * 6}, suite_hash="h2")
    result = StatsGate().decide(base, [pr], _cfg(), metrics=["refusal", "faithfulness"])
    assert [m.metric for m in result.metrics] == ["refusal", "faithfulness"]
    assert result.notes == [
        "suite changed since baseline (hash h1→h2): re-run `evalbot baseline`. This is an infra error, not a pass."
    ]
    assert result.infra is True
    assert result.verdict == "warn"
    assert result.exit_code() == 3
    assert result.suite_name == "suite"

    same = StatsGate().decide(base, [make_run({"faithfulness": [0.5] * 6})], _cfg(), metrics=["faithfulness"])
    assert same.notes == []

    default = StatsGate().decide(base, [make_run({"refusal": [0.5] * 6, "faithfulness": [0.5] * 6})], _cfg())
    assert [m.metric for m in default.metrics] == ["faithfulness", "latency", "refusal"]


def test_pairs_cases_present_in_every_run() -> None:
    base = _baseline({"faithfulness": [0.9] * 5 + [0.1]})
    pr = [make_run({"faithfulness": [0.9] * 5})]
    mv = StatsGate().decide(base, pr, _cfg(), metrics=["faithfulness"]).metrics[0]
    assert mv.n_cases == 5
    assert mv.base_mean == pytest.approx(0.9)
    assert mv.delta == pytest.approx(0.0)

    slow = [540.0] * 5 + [1.0]
    latency = (
        StatsGate()
        .decide(
            _baseline({"faithfulness": [0.9] * 6}, latency=[40.0] * 6),
            [make_run({"faithfulness": [0.9] * 6}, latency=slow, errors={5})],
            _cfg(gated=["latency"]),
            metrics=["latency"],
        )
        .metrics[0]
    )
    assert latency.n_cases == 5
    assert latency.verdict == "fail"
    assert latency.delta == pytest.approx(500.0)


def test_missing_metric_is_not_a_pass() -> None:
    base = _baseline({"faithfulness": [0.9] * 8, "correctness": [0.8] * 8})
    pr = make_run({"correctness": [0.8] * 8})
    result = StatsGate().decide(base, [pr], _cfg(), metrics=["faithfulness", "correctness"])
    by = {m.metric: m for m in result.metrics}
    assert by["faithfulness"].n_cases == 0
    assert by["faithfulness"].verdict == "warn"
    assert "absent" in by["faithfulness"].reasoning
    assert by["correctness"].verdict == "pass"
    assert result.infra is True
    assert result.verdict == "warn"
    assert result.exit_code() == 3
    assert any("faithfulness" in note and "infra" in note.lower() for note in result.notes)


def _with_judge_errors(run: RunResult, indexes: list[int], metric: str = "faithfulness") -> RunResult:
    extra = [
        CaseResult(
            case_id=f"c{i}",
            response=Response(answer="a", latency_ms=40.0),
            judge_errors={metric: "judge timeout"},
        )
        for i in indexes
    ]
    return run.model_copy(update={"cases": [*run.cases, *extra]})


def test_judge_errors_that_drop_cases_do_not_pass() -> None:
    base = _baseline({"faithfulness": [0.9] * 10})
    pr = _with_judge_errors(make_run({"faithfulness": [0.9] * 8}), [8, 9])
    result = StatsGate().decide(base, [pr], _cfg(), metrics=["faithfulness"])
    mv = result.metrics[0]
    assert mv.n_cases == 8
    assert mv.verdict == "warn"
    assert "judge errors" in mv.reasoning
    assert result.infra is True
    assert result.exit_code() == 3

    light = StatsGate().decide(
        base,
        [_with_judge_errors(make_run({"faithfulness": [0.9] * 9}), [9])],
        _cfg(),
        metrics=["faithfulness"],
    )
    assert light.metrics[0].verdict == "warn"
    assert light.infra is False
    assert "not a pass" in light.metrics[0].reasoning


def test_offline_pr_against_llm_baseline_is_infra() -> None:
    base = _baseline(
        {"faithfulness": [0.9] * 8}, judge="openai/gpt-4.1-mini", judge_model="openai/gpt-4.1-mini"
    )
    pr = make_run({"faithfulness": [0.9] * 8}, judge="offline", judge_model="offline")
    result = StatsGate().decide(base, [pr], _cfg(), metrics=["faithfulness"])
    assert result.infra is True
    assert result.verdict == "warn"
    assert result.exit_code() == 3
    assert any("scorer mismatch" in note for note in result.notes)
    assert any("offline" in note for note in result.notes)


def test_empty_runs_raise() -> None:
    run = make_run({"faithfulness": [0.5] * 5})
    cfg = _cfg()
    with pytest.raises(ValueError, match="non-empty"):
        StatsGate().decide([], [run], cfg)
    with pytest.raises(ValueError, match="non-empty"):
        StatsGate().decide([run], [], cfg)


def test_lower_better_metric_fails_when_it_increases() -> None:
    result = StatsGate().decide(
        _baseline({"false_approvals": [0.1] * 8}),
        [make_run({"false_approvals": [0.5] * 8}, run_id="p")],
        _cfg(gated=["false_approvals"], directions={"false_approvals": "lower"}),
        metrics=["false_approvals"],
    )
    verdict = result.metrics[0]
    assert result.verdict == "fail"
    assert verdict.verdict == "fail"
    assert verdict.base_mean == pytest.approx(0.1)
    assert verdict.pr_mean == pytest.approx(0.5)
    assert verdict.delta == pytest.approx(0.4)
    assert verdict.ci_low > 0
    assert verdict.cited_cases
    assert verdict.cited_cases[0].delta > 0


def test_lower_better_metric_passes_when_unchanged_and_improves_when_it_drops() -> None:
    held = StatsGate().decide(
        _baseline({"false_approvals": [0.2] * 8}),
        [make_run({"false_approvals": [0.2] * 8}, run_id="p")],
        _cfg(gated=["false_approvals"], directions={"false_approvals": "lower"}),
        metrics=["false_approvals"],
    )
    assert held.verdict == "pass"
    assert held.metrics[0].delta == pytest.approx(0.0)
    better = StatsGate().decide(
        _baseline({"false_approvals": [0.8] * 8}),
        [make_run({"false_approvals": [0.1] * 8}, run_id="p")],
        _cfg(gated=["false_approvals"], directions={"false_approvals": "lower"}),
        metrics=["false_approvals"],
    )
    assert better.verdict == "pass"
    assert better.metrics[0].improved
    assert better.metrics[0].delta < 0
