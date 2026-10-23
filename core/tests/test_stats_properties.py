"""Property checks for the paired bootstrap gate.

Identical replicates must not fail, a uniform −0.1 shift on a gated metric must fail, and the
percentile interval should cover a known normal mean about 95% of the time.
"""

from __future__ import annotations

import math

import numpy as np
from hypothesis import given, settings
from hypothesis import strategies as st

from evalcore.models import CaseResult, GateConfig, Response, RunResult, Score
from evalcore.stats import StatsGate, paired_bootstrap_ci


def make_run(values: list[float], *, latency: float = 30.0, run_id: str = "run") -> RunResult:
    cases = [
        CaseResult(
            case_id=f"c{i}",
            response=Response(answer="a", latency_ms=latency),
            scores={"faithfulness": Score(value=v, samples=[v, v])},
        )
        for i, v in enumerate(values)
    ]
    return RunResult(run_id=run_id, suite_name="suite", suite_hash="h", target="t", cases=cases)


@settings(deadline=None, max_examples=25)
@given(
    scores=st.lists(
        st.floats(
            min_value=0.0,
            max_value=1.0,
            allow_nan=False,
            allow_infinity=False,
            allow_subnormal=False,
            width=32,
        ),
        min_size=5,
        max_size=40,
    )
)
def test_identical_runs_never_fail(scores: list[float]) -> None:
    run = make_run(scores)
    result = StatsGate().decide([run, run, run], [run], GateConfig(bootstrap=500), seed=0)
    assert result.verdict != "fail"
    assert all(m.verdict != "fail" for m in result.metrics)


@st.composite
def _shifted(draw: st.DrawFn) -> tuple[list[list[float]], list[float]]:
    n = draw(st.integers(min_value=30, max_value=36))
    means = draw(
        st.lists(
            st.floats(
                min_value=0.2, max_value=1.0, allow_nan=False, allow_infinity=False, allow_subnormal=False
            ),
            min_size=n,
            max_size=n,
        )
    )
    base: list[list[float]] = []
    for _ in range(3):
        noise = draw(
            st.lists(
                st.floats(
                    min_value=-0.01,
                    max_value=0.01,
                    allow_nan=False,
                    allow_infinity=False,
                    allow_subnormal=False,
                ),
                min_size=n,
                max_size=n,
            )
        )
        base.append([m + e for m, e in zip(means, noise, strict=True)])
    pr: list[float] = []
    for i in range(n):
        col = [run[i] for run in base]
        head = col[0]
        avg = head if all(v == head for v in col) else math.fsum(col) / len(col)
        pr.append(avg - 0.1)
    return base, pr


@settings(deadline=None, max_examples=20)
@given(_shifted())
def test_injected_shift_always_fails(data: tuple[list[list[float]], list[float]]) -> None:
    base_vals, pr_vals = data
    base = [make_run(vals, run_id=f"b{i}") for i, vals in enumerate(base_vals)]
    pr = [make_run(pr_vals, run_id="p")]
    result = StatsGate().decide(base, pr, GateConfig(bootstrap=400), seed=0)
    mv = next(m for m in result.metrics if m.metric == "faithfulness")
    assert mv.gated
    assert mv.verdict == "fail"
    assert result.verdict == "fail"


def _binary_run(values: list[float], run_id: str) -> RunResult:
    cases = [
        CaseResult(
            case_id=f"c{i}",
            response=Response(answer="a", latency_ms=40.0),
            scores={"faithfulness": Score(value=float(v), samples=[float(v)])},
        )
        for i, v in enumerate(values)
    ]
    return RunResult(run_id=run_id, suite_name="suite", suite_hash="h", target="t", cases=cases)


def _noop_nonpass_rate(*, cached: bool, n_sims: int = 160, seed: int = 0) -> float:
    """Share of no-change binary gates that are not pass.

    40 cases, 3 baseline runs, 1 PR run. ``cached`` repeats the first baseline draw so the
    run SD and the judge SD are both zero, which is what a judge cache does.
    """
    rng = np.random.default_rng(seed)
    cfg = GateConfig(bootstrap=200, gated=["faithfulness"])
    nonpass = 0
    for i in range(n_sims):
        draws = [(rng.random(40) < 0.7).astype(float) for _ in range(4)]
        if cached:
            draws[1] = draws[0]
            draws[2] = draws[0]
        base = [_binary_run(draws[k].tolist(), f"b{k}") for k in range(3)]
        pr = [_binary_run(draws[3].tolist(), "p")]
        result = StatsGate().decide(base, pr, cfg, metrics=["faithfulness"], seed=i)
        if result.verdict != "pass":
            nonpass += 1
    return nonpass / n_sims


def test_binary_noop_false_positive_rate_stays_under_ten_percent() -> None:
    independent = _noop_nonpass_rate(cached=False)
    cached = _noop_nonpass_rate(cached=True, seed=1)
    assert independent <= 0.10, independent
    assert cached <= 0.10, cached


def test_clear_binary_regression_still_fails() -> None:
    base_vals = [1.0] * 40
    pr_vals = [0.0] * 16 + [1.0] * 24
    base = [_binary_run(base_vals, f"b{i}") for i in range(3)]
    result = StatsGate().decide(
        base,
        [_binary_run(pr_vals, "p")],
        GateConfig(bootstrap=300, gated=["faithfulness"]),
        metrics=["faithfulness"],
    )
    mv = next(m for m in result.metrics if m.metric == "faithfulness")
    assert mv.verdict == "fail"
    assert result.verdict == "fail"


def test_percentile_ci_covers_about_95_percent() -> None:
    rng = np.random.default_rng(12345)
    n = 40
    n_sets = 300
    true_mean = 0.0
    covered = 0
    for i in range(n_sets):
        deltas = rng.normal(true_mean, 0.1, size=n)
        lo, hi = paired_bootstrap_ci(deltas, n_boot=1000, alpha=0.05, seed=i)
        if lo <= true_mean <= hi:
            covered += 1
    rate = covered / n_sets
    assert 0.91 <= rate <= 0.98, rate
