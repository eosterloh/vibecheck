"""Statistical regression gate: paired deltas, noise floor, Bonferroni CIs."""

from __future__ import annotations

import math
from collections.abc import Iterable

import numpy as np

from ..models import CaseDelta, GateConfig, GateResult, MetricVerdict, RunResult, Verdict
from .bootstrap import paired_bootstrap_ci
from .noise import noise_stats

_MIN_CASES = 5


def worst_verdict(verdicts: Iterable[str]) -> Verdict:
    """fail > warn > pass. An empty iterable is pass."""
    found = set(verdicts)
    if "fail" in found:
        return "fail"
    if "warn" in found:
        return "warn"
    return "pass"


class StatsGate:
    """Decide a PR from paired bootstrap CIs and the baseline noise floor."""

    def decide(
        self,
        base: list[RunResult],
        pr: list[RunResult],
        cfg: GateConfig,
        *,
        metrics: list[str] | None = None,
        seed: int = 0,
    ) -> GateResult:
        if not base or not pr:
            raise ValueError("base and pr must both be non-empty")
        chosen = list(metrics) if metrics is not None else _default_metrics([*base, *pr])
        gated = set(cfg.gated)
        runs = [*base, *pr]
        n_gated = sum(1 for metric in chosen if metric in gated and _has_values(runs, metric))
        alpha_eff = cfg.alpha / max(n_gated, 1)
        verdicts = [
            _metric_verdict(base, pr, cfg, metric, alpha_eff=alpha_eff, gated=metric in gated, seed=seed)
            for metric in chosen
        ]
        overall = worst_verdict(v.verdict for v in verdicts)
        return GateResult(
            verdict=overall,
            decider="stats",
            stats_verdict=overall,
            reasoning=_summary(verdicts),
            borderline=any(v.borderline for v in verdicts),
            metrics=verdicts,
            base_runs=len(base),
            pr_runs=len(pr),
            suite_name=base[0].suite_name,
            notes=_suite_notes(base, pr),
        )


def _default_metrics(runs: list[RunResult]) -> list[str]:
    keys: set[str] = set()
    for run in runs:
        for case in run.cases:
            keys.update(case.scores)
    if any(case.response.error is None for run in runs for case in run.cases):
        keys.add("latency")
    return sorted(keys)


def _has_values(runs: list[RunResult], metric: str) -> bool:
    return any(run.values(metric) for run in runs)


def _paired_ids(base: list[RunResult], pr: list[RunResult], metric: str) -> list[str]:
    maps = [run.values(metric) for run in (*base, *pr)]
    common = set.intersection(*(set(m) for m in maps))
    return [cid for cid in maps[0] if cid in common]


def _per_case_means(runs: list[RunResult], metric: str, case_ids: list[str]) -> np.ndarray:
    """Per-case mean across runs. Identical replicates stay bit-exact (no mean drift)."""
    if not case_ids:
        return np.zeros(0, dtype=float)
    maps = [run.values(metric) for run in runs]
    out = np.empty(len(case_ids), dtype=float)
    for i, cid in enumerate(case_ids):
        vals = [m[cid] for m in maps]
        head = vals[0]
        out[i] = head if all(v == head for v in vals) else math.fsum(vals) / len(vals)
    return out


def _summary(verdicts: list[MetricVerdict]) -> str:
    fails = [v.metric for v in verdicts if v.verdict == "fail"]
    if not fails:
        noun = "metric" if len(verdicts) == 1 else "metrics"
        return f"no real regressions ({len(verdicts)} {noun} within noise)"
    noun = "regression" if len(fails) == 1 else "regressions"
    return f"{len(fails)} gated {noun}: {', '.join(fails)}"


def _suite_notes(base: list[RunResult], pr: list[RunResult]) -> list[str]:
    anchor = base[0].suite_hash
    for run in (*base, *pr):
        if run.suite_hash != anchor:
            return [
                f"suite changed since baseline (hash {anchor}→{run.suite_hash}): re-run `evalbot baseline`"
            ]
    return []


def _signed(x: float, digits: int = 3) -> str:
    return f"{x:+.{digits}f}".replace("-", "−")


def _score_reasoning(
    delta: float,
    lo: float,
    hi: float,
    *,
    alpha: float,
    alpha_eff: float,
    thr: float,
    floor: float,
    min_effect: float,
    kind: str,
) -> str:
    level = f"{(1.0 - alpha) * 100:.0f}"
    head = f"Δ {_signed(delta)} ({level}% CI {_signed(lo)}…{_signed(hi)}, Bonferroni α={alpha_eff:.3f})"
    floor_txt = f"(noise floor {floor:.3f})"
    if kind == "fail":
        return f"{head} beyond threshold {thr:.3f} {floor_txt}"
    if kind == "warn_neg":
        return f"{head} below zero within threshold {thr:.3f} {floor_txt}"
    if kind == "warn_cross":
        return f"{head} crosses zero; drop exceeds min effect {min_effect:.3f} but is not significant {floor_txt}"
    if kind == "improved":
        return f"{head} improved beyond threshold {thr:.3f} {floor_txt}"
    return f"{head} within threshold {thr:.3f} {floor_txt}"


def _cited(
    case_ids: list[str],
    base: np.ndarray,
    pr: np.ndarray,
    *,
    verdict: str,
    improved: bool,
    latency: bool,
) -> list[CaseDelta]:
    rows = [(float(pr[i] - base[i]), cid, float(base[i]), float(pr[i])) for i, cid in enumerate(case_ids)]
    if latency:
        if verdict in ("fail", "warn"):
            rows = [row for row in rows if row[0] > 0]
            rows.sort(key=lambda row: -row[0])
        elif improved:
            rows = [row for row in rows if row[0] < 0]
            rows.sort(key=lambda row: row[0])
        else:
            rows = []
    elif verdict in ("fail", "warn"):
        rows = [row for row in rows if row[0] < 0]
        rows.sort(key=lambda row: row[0])
    elif improved:
        rows = [row for row in rows if row[0] > 0]
        rows.sort(key=lambda row: -row[0])
    else:
        rows = []
    return [CaseDelta(case_id=cid, base=b, pr=p, delta=d) for d, cid, b, p in rows[:5]]


def _metric_verdict(
    base: list[RunResult],
    pr: list[RunResult],
    cfg: GateConfig,
    metric: str,
    *,
    alpha_eff: float,
    gated: bool,
    seed: int,
) -> MetricVerdict:
    if metric == "latency":
        return _latency_verdict(base, pr, cfg, alpha_eff=alpha_eff, gated=gated, seed=seed)
    return _score_verdict(base, pr, cfg, metric, alpha_eff=alpha_eff, gated=gated, seed=seed)


def _ci(deltas: np.ndarray, *, n_boot: int, alpha: float, seed: int) -> tuple[float, float]:
    n = int(deltas.size)
    if n >= 2:
        return paired_bootstrap_ci(deltas, n_boot=n_boot, alpha=alpha, seed=seed)
    if n == 1:
        point = float(deltas[0])
        return (point, point)
    return (0.0, 0.0)


def _score_verdict(
    base: list[RunResult],
    pr: list[RunResult],
    cfg: GateConfig,
    metric: str,
    *,
    alpha_eff: float,
    gated: bool,
    seed: int,
) -> MetricVerdict:
    ids = _paired_ids(base, pr, metric)
    n = len(ids)
    b = _per_case_means(base, metric, ids)
    p = _per_case_means(pr, metric, ids)
    deltas = p - b
    delta = float(deltas.mean()) if n else 0.0
    base_mean = float(b.mean()) if n else 0.0
    pr_mean = float(p.mean()) if n else 0.0
    lo, hi = _ci(deltas, n_boot=cfg.bootstrap, alpha=alpha_eff, seed=seed)
    noise = noise_stats(base, metric, ids)
    thr = max(cfg.min_effect, noise.floor)
    if n < _MIN_CASES:
        return MetricVerdict(
            metric=metric,
            gated=gated,
            verdict="pass",
            base_mean=base_mean,
            pr_mean=pr_mean,
            delta=delta,
            ci_low=lo,
            ci_high=hi,
            noise_floor=noise.floor,
            threshold=thr,
            n_cases=n,
            reasoning=f"insufficient paired cases (n={n})",
        )
    fail = delta < -thr and hi < 0.0
    # A CI touching zero from below (hi == 0, common with few binary cases) counts as crossing zero.
    crosses = lo < 0.0 <= hi
    warn = (hi < 0.0 and not fail) or (crosses and delta < -cfg.min_effect)
    improved = delta > thr and lo > 0.0
    borderline = bool(gated and lo < -thr < hi)
    if fail:
        kind = "fail"
        verdict: Verdict = "fail"
    elif warn:
        kind = "warn_neg" if hi < 0.0 else "warn_cross"
        verdict = "warn"
    elif improved:
        kind = "improved"
        verdict = "pass"
    else:
        kind = "pass"
        verdict = "pass"
    reasoning = _score_reasoning(
        delta,
        lo,
        hi,
        alpha=cfg.alpha,
        alpha_eff=alpha_eff,
        thr=thr,
        floor=noise.floor,
        min_effect=cfg.min_effect,
        kind=kind,
    )
    if verdict == "fail" and not gated:
        verdict = "warn"
        borderline = False
        reasoning = f"{reasoning} (warn-only metric)"
    return MetricVerdict(
        metric=metric,
        gated=gated,
        verdict=verdict,
        improved=improved,
        base_mean=base_mean,
        pr_mean=pr_mean,
        delta=delta,
        ci_low=lo,
        ci_high=hi,
        noise_floor=noise.floor,
        threshold=thr,
        n_cases=n,
        reasoning=reasoning,
        borderline=borderline,
        cited_cases=_cited(ids, b, p, verdict=verdict, improved=improved, latency=False),
    )


def _latency_text(pct: float, abs_ms: float, kind: str) -> str:
    pct_txt = f"{pct:+.0%}" if math.isfinite(pct) else "+inf"
    base = f"p95 {pct_txt} ({abs_ms:+.0f} ms)"
    if kind == "warn_one":
        return f"{base} exceeds one latency limit"
    if kind == "improved":
        return f"{base} improved"
    if kind == "pass":
        return f"{base} within limits"
    return base


def _latency_verdict(
    base: list[RunResult],
    pr: list[RunResult],
    cfg: GateConfig,
    *,
    alpha_eff: float,
    gated: bool,
    seed: int,
) -> MetricVerdict:
    ids = _paired_ids(base, pr, "latency")
    n = len(ids)
    b = _per_case_means(base, "latency", ids)
    p = _per_case_means(pr, "latency", ids)
    empty = MetricVerdict(
        metric="latency",
        gated=gated,
        verdict="pass",
        base_mean=0.0,
        pr_mean=0.0,
        delta=0.0,
        ci_low=1.0,
        ci_high=1.0,
        noise_floor=0.0,
        threshold=cfg.latency_ms,
        n_cases=n,
        reasoning=f"insufficient paired cases (n={n})",
    )
    if n < _MIN_CASES:
        if n == 0:
            return empty
        p50_base = float(np.percentile(b, 50))
        p95_base = float(np.percentile(b, 95))
        p50_pr = float(np.percentile(p, 50))
        p95_pr = float(np.percentile(p, 95))
        return empty.model_copy(
            update={
                "base_mean": p95_base,
                "pr_mean": p95_pr,
                "delta": p95_pr - p95_base,
                "extra": {
                    "p50_base": p50_base,
                    "p50_pr": p50_pr,
                    "p95_base": p95_base,
                    "p95_pr": p95_pr,
                    "pct_change": (p95_pr / p95_base - 1.0) if p95_base > 0 else 0.0,
                },
            }
        )
    p50_base = float(np.percentile(b, 50))
    p95_base = float(np.percentile(b, 95))
    p50_pr = float(np.percentile(p, 50))
    p95_pr = float(np.percentile(p, 95))
    abs_ms = p95_pr - p95_base
    if p95_base > 0:
        pct = p95_pr / p95_base - 1.0
    elif p95_pr > 0:
        pct = math.inf
    else:
        pct = 0.0
    log_ratio = np.log(np.maximum(p, 1.0) / np.maximum(b, 1.0))
    log_lo, log_hi = _ci(log_ratio, n_boot=cfg.bootstrap, alpha=alpha_eff, seed=seed)
    ci_low, ci_high = float(np.exp(log_lo)), float(np.exp(log_hi))
    pct_hit = pct > cfg.latency_pct
    ms_hit = abs_ms > cfg.latency_ms
    ci_above = ci_low > 1.0
    fail = pct_hit and ms_hit and ci_above
    warn_one = ci_above and (pct_hit != ms_hit)
    improved = pct < -cfg.latency_pct and abs_ms < -cfg.latency_ms and ci_high < 1.0
    if fail:
        kind = "fail"
        verdict: Verdict = "fail"
    elif warn_one:
        kind = "warn_one"
        verdict = "warn"
    elif improved:
        kind = "improved"
        verdict = "pass"
    else:
        kind = "pass"
        verdict = "pass"
    reasoning = _latency_text(pct, abs_ms, kind)
    if verdict == "fail" and not gated:
        verdict = "warn"
        reasoning = f"{reasoning} (warn-only metric)"
    extra_pct = float(pct) if math.isfinite(pct) else 0.0
    return MetricVerdict(
        metric="latency",
        gated=gated,
        verdict=verdict,
        improved=improved,
        base_mean=p95_base,
        pr_mean=p95_pr,
        delta=abs_ms,
        ci_low=ci_low,
        ci_high=ci_high,
        noise_floor=0.0,
        threshold=cfg.latency_ms,
        n_cases=n,
        reasoning=reasoning,
        borderline=False,
        cited_cases=_cited(ids, b, p, verdict=verdict, improved=improved, latency=True),
        extra={
            "p50_base": p50_base,
            "p50_pr": p50_pr,
            "p95_base": p95_base,
            "p95_pr": p95_pr,
            "pct_change": extra_pct,
        },
    )
