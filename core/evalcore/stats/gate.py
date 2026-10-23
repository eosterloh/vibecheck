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
        verdicts, quality_notes, infra = _apply_degraded(base, pr, verdicts)
        notes = [*_suite_notes(base, pr), *_scorer_notes(base, pr), *quality_notes]
        if any("infra error" in note.lower() for note in notes):
            infra = True
        overall = worst_verdict(v.verdict for v in verdicts)
        if infra and overall == "pass":
            overall = "warn"
        return GateResult(
            verdict=overall,
            decider="stats",
            stats_verdict=overall,
            reasoning=_summary(verdicts) if not infra else notes[0],
            borderline=any(v.borderline for v in verdicts),
            metrics=verdicts,
            base_runs=len(base),
            pr_runs=len(pr),
            suite_name=base[0].suite_name,
            notes=notes,
            infra=infra,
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
                f"suite changed since baseline (hash {anchor}→{run.suite_hash}): re-run `evalbot baseline`. "
                "This is an infra error, not a pass."
            ]
    return []


def _offline_vs_other(names: set[str]) -> bool:
    """True when one side is the offline heuristic and the other is a different scorer."""
    kinds = {name for name in names if name not in {"deterministic", "replay"}}
    has_offline = "offline" in kinds
    has_other = any(name != "offline" for name in kinds)
    return has_offline and has_other


def _score_judges(runs: list[RunResult], metric: str) -> set[str]:
    found: set[str] = set()
    for run in runs:
        for case in run.cases:
            score = case.scores.get(metric)
            if score is not None:
                found.add(score.judge)
    return found


def _scorer_notes(base: list[RunResult], pr: list[RunResult]) -> list[str]:
    notes: list[str] = []
    metrics: set[str] = set()
    for run in (*base, *pr):
        for case in run.cases:
            metrics.update(case.scores)
    flagged = False
    for metric in sorted(metrics):
        base_judges = _score_judges(base, metric)
        pr_judges = _score_judges(pr, metric)
        if base_judges != pr_judges and _offline_vs_other(base_judges | pr_judges):
            flagged = True
            notes.append(
                f"scorer mismatch on {metric}: baseline uses {', '.join(sorted(base_judges)) or 'no scores'}, "
                f"PR uses {', '.join(sorted(pr_judges)) or 'no scores'}. "
                "An offline heuristic is not comparable to an LLM judge (common on fork PRs with no API key). "
                "Infra error, not a pass."
            )
    if not flagged and _offline_vs_other({r.judge_model for r in base} | {r.judge_model for r in pr}):
        base_models = sorted({r.judge_model for r in base})
        pr_models = sorted({r.judge_model for r in pr})
        if base_models != pr_models:
            notes.append(
                f"scorer mismatch: baseline judge is {', '.join(base_models)}, PR judge is {', '.join(pr_models)}. "
                "An offline heuristic is not comparable to an LLM judge (common on fork PRs with no API key). "
                "Infra error, not a pass."
            )
    return notes


def _dropped_case_ids(base: list[RunResult], pr: list[RunResult], metric: str) -> set[str]:
    if metric == "latency":
        return set()
    paired = set(_paired_ids(base, pr, metric))
    dropped: set[str] = set()
    for run in (*base, *pr):
        for case in run.cases:
            if metric in case.judge_errors and case.case_id not in paired:
                dropped.add(case.case_id)
    return dropped


def _apply_degraded(
    base: list[RunResult], pr: list[RunResult], verdicts: list[MetricVerdict]
) -> tuple[list[MetricVerdict], list[str], bool]:
    """Missing metrics and judge errors become warn or an infra error, never a silent pass."""
    notes: list[str] = []
    infra = False
    updated: list[MetricVerdict] = []
    for mv in verdicts:
        dropped = _dropped_case_ids(base, pr, mv.metric)
        changes: dict[str, object] = {}
        if mv.n_cases == 0 and mv.verdict == "pass":
            changes["verdict"] = "warn"
            changes["reasoning"] = f"{mv.metric} is absent from the paired runs (n=0); not a pass"
        if mv.n_cases == 0 and mv.gated:
            infra = True
            notes.append(
                f"{mv.metric} is gated but has no paired cases (the metric disappeared, "
                "for example the endpoint stopped returning contexts). Infra error, not a pass."
            )
        if dropped:
            reason = changes.get("reasoning", mv.reasoning)
            extra = f"{len(dropped)} case(s) dropped by judge errors"
            if mv.verdict == "pass" and "verdict" not in changes:
                changes["verdict"] = "warn"
                changes["reasoning"] = f"{reason}; {extra}; not a pass"
            else:
                changes["reasoning"] = f"{reason}; {extra}"
            denom = mv.n_cases + len(dropped)
            if mv.gated and denom and len(dropped) / denom >= 0.2:
                infra = True
                notes.append(
                    f"{mv.metric}: judge errors dropped {len(dropped)} of {denom} cases. Infra error, not a pass."
                )
        updated.append(mv.model_copy(update=changes) if changes else mv)
    return updated, notes, infra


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
    lower: bool = False,
) -> str:
    level = f"{(1.0 - alpha) * 100:.0f}"
    head = f"Δ {_signed(delta)} ({level}% CI {_signed(lo)}…{_signed(hi)}, Bonferroni α={alpha_eff:.3f})"
    floor_txt = f"(noise floor {floor:.3f})"
    if kind == "fail":
        return f"{head} beyond threshold {thr:.3f} {floor_txt}"
    if kind == "warn_neg":
        side = "above zero" if lower else "below zero"
        return f"{head} {side} within threshold {thr:.3f} {floor_txt}"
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
    lower: bool = False,
) -> list[CaseDelta]:
    rows = [(float(pr[i] - base[i]), cid, float(base[i]), float(pr[i])) for i, cid in enumerate(case_ids)]
    # Latency and lower-better scores get worse when the raw number rises.
    if latency or lower:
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
    lower = cfg.directions.get(metric) == "lower"
    ids = _paired_ids(base, pr, metric)
    n = len(ids)
    b = _per_case_means(base, metric, ids)
    p = _per_case_means(pr, metric, ids)
    raw = p - b
    # Orient the series so a negative delta is a regression, then publish the raw numbers.
    oriented = -raw if lower else raw
    delta_o = float(oriented.mean()) if n else 0.0
    delta = float(raw.mean()) if n else 0.0
    base_mean = float(b.mean()) if n else 0.0
    pr_mean = float(p.mean()) if n else 0.0
    lo_o, hi_o = _ci(oriented, n_boot=cfg.bootstrap, alpha=alpha_eff, seed=seed)
    lo, hi = (-hi_o, -lo_o) if lower else (lo_o, hi_o)
    noise = noise_stats(base, metric, ids)
    thr = max(cfg.min_effect, noise.floor)
    fail = delta_o < -thr and hi_o < 0.0
    # A CI that includes zero is sampling noise. Treating "crosses zero and delta < -min_effect"
    # as a warn false-warned about a quarter of binary no-op suites (40 cases, 3 baseline runs).
    warn = hi_o < 0.0 and not fail
    improved = delta_o > thr and lo_o > 0.0
    borderline = bool(gated and n >= _MIN_CASES and lo_o < -thr < hi_o)
    if n == 0:
        verdict = "warn"
        reasoning = f"{metric} is absent from the paired runs (n=0); not a pass"
        borderline = False
    else:
        if fail:
            kind = "fail"
            verdict = "fail"
        elif warn:
            kind = "warn_neg"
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
            lower=lower,
        )
        if n < _MIN_CASES:
            borderline = False
            if verdict == "pass":
                reasoning = f"insufficient paired cases (n={n})"
            else:
                verdict = "warn"
                reasoning = f"insufficient paired cases (n={n}); not a pass. {reasoning}"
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
        cited_cases=_cited(ids, b, p, verdict=verdict, improved=improved, latency=False, lower=lower),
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
    if n == 0:
        return MetricVerdict(
            metric="latency",
            gated=gated,
            verdict="warn",
            base_mean=0.0,
            pr_mean=0.0,
            delta=0.0,
            ci_low=1.0,
            ci_high=1.0,
            noise_floor=0.0,
            threshold=cfg.latency_ms,
            n_cases=0,
            reasoning="latency is absent from the paired runs (n=0); not a pass",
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
    if n < _MIN_CASES:
        if verdict == "pass":
            reasoning = f"insufficient paired cases (n={n})"
        else:
            verdict = "warn"
            reasoning = f"insufficient paired cases (n={n}); not a pass. {reasoning}"
    elif verdict == "fail" and not gated:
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
