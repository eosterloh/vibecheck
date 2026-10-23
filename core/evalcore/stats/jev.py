"""Gate decider: stats in, jev decides when it is explicitly selected.

The stats rule (StatsGate) always runs. When the decider is ``jev`` (or ``auto`` and ``EVALBOT_JEV`` is
set), that output goes to the jev model via OpenRouter. jev may rule on borderline or warn cases. Overturning
a significant, non-borderline stats fail requires confidence at or above ``gate.jev_override_confidence``.
The overall verdict is never better than the merged per-metric verdicts. ``OPENROUTER_API_KEY`` alone does
not select jev, because judges use that key too. If jev is unavailable the stats verdict stands.
"""

from __future__ import annotations

import hashlib
import json
import os
import statistics
from pathlib import Path
from typing import Any

import httpx

from ..cache import DEFAULT_CACHE_DIR, JsonCache
from ..models import CaseDelta, GateConfig, GateResult, MetricVerdict, RunResult
from .gate import StatsGate, worst_verdict

OPENROUTER_URL = "https://openrouter.ai/api/v1"
VERDICTS = ("pass", "warn", "fail")
_RANK = {"pass": 0, "warn": 1, "fail": 2}
SYSTEM_PROMPT_VERSION = "v2"

SYSTEM_PROMPT = """You decide whether a pull request regressed an LLM application, given paired evaluation
statistics (PR runs vs baseline runs on main, same test cases). Treat differences inside the noise floor or with
confidence intervals crossing zero as noise, not regressions. Gated metrics may fail the PR; warn-only metrics
can at most warn. You may change a borderline or warn result. Do not overturn a significant stats fail unless
you are highly confident it is noise, and do not mark the overall verdict better than the worst metric.
Cite the case ids that drive each non-pass verdict.

Return JSON only:
{"overall": {"verdict": "pass|warn|fail", "confidence": 0-1, "reasoning": "one or two sentences"},
 "metrics": {"<metric>": {"verdict": "pass|warn|fail", "confidence": 0-1, "reasoning": "...",
                          "cited_cases": ["case-id", ...]}}}"""


def decision_cache_key(model: str, payload: dict[str, Any], prompt_version: str | None = None) -> str:
    version = SYSTEM_PROMPT_VERSION if prompt_version is None else prompt_version
    raw = json.dumps({"model": model, "prompt": version, "payload": payload}, sort_keys=True)
    return hashlib.sha256(raw.encode()).hexdigest()[:32]


def _confidence(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value)


def _jev_requested(cfg: GateConfig) -> bool:
    if cfg.decider == "stats":
        return False
    if cfg.decider == "jev":
        return True
    flag = os.environ.get("EVALBOT_JEV", "").strip().lower()
    return flag in {"1", "true", "yes", "on"}


def _openrouter_key(explicit: str | None) -> str | None:
    return explicit or os.environ.get("OPENROUTER_API_KEY") or None


def build_payload(
    stats: GateResult, base: list[RunResult], pr: list[RunResult], cfg: GateConfig
) -> dict[str, Any]:
    metrics = [m.metric for m in stats.metrics]
    per_case: dict[str, list[dict[str, Any]]] = {}
    history: dict[str, list[float]] = {}
    flaky: dict[str, list[str]] = {}
    for m in metrics:
        base_vals = [r.values(m) for r in base]
        pr_vals = [r.values(m) for r in pr]
        common = set.intersection(*(set(v) for v in base_vals + pr_vals)) if base_vals and pr_vals else set()
        deltas: list[dict[str, Any]] = []
        for cid in sorted(common):
            b = statistics.fmean(v[cid] for v in base_vals)
            p = statistics.fmean(v[cid] for v in pr_vals)
            deltas.append({"case_id": cid, "base": round(b, 4), "pr": round(p, 4), "delta": round(p - b, 4)})
        deltas.sort(key=lambda d: abs(d["delta"]), reverse=True)
        per_case[m] = deltas[:15]
        history[m] = [round(statistics.fmean(v.values()), 4) for v in base_vals if v]
        if m != "latency" and len(base_vals) > 1:
            flaky[m] = [cid for cid in sorted(common) if statistics.stdev(v[cid] for v in base_vals) > 0.2][
                :20
            ]
    return {
        "task": "llm_eval_regression_gate",
        "suite": stats.suite_name,
        "base_runs": stats.base_runs,
        "pr_runs": stats.pr_runs,
        "config": {
            "min_effect": cfg.min_effect,
            "gated": cfg.gated,
            "alpha": cfg.alpha,
            "latency_pct": cfg.latency_pct,
            "latency_ms": cfg.latency_ms,
        },
        "metrics": [
            {
                "metric": v.metric,
                "gated": v.gated,
                "direction": cfg.directions.get(v.metric, "lower" if v.metric == "latency" else "higher"),
                "base_mean": round(v.base_mean, 4),
                "pr_mean": round(v.pr_mean, 4),
                "delta": round(v.delta, 4),
                "ci_low": round(v.ci_low, 4),
                "ci_high": round(v.ci_high, 4),
                "noise_floor": round(v.noise_floor, 4),
                "threshold": round(v.threshold, 4),
                "n_cases": v.n_cases,
                "stats_verdict": v.verdict,
                "borderline": v.borderline,
                "extra": v.extra,
            }
            for v in stats.metrics
        ],
        "per_case_deltas": per_case,
        "history": history,
        "flaky_cases": flaky,
        "stats_overall": stats.stats_verdict,
    }


def _verdict(x: Any) -> str:
    v = str(x or "").strip().lower()
    if v not in VERDICTS:
        raise ValueError(f"invalid verdict {x!r}")
    return v


def _allow_metric_change(
    mv: MetricVerdict, new: str, confidence: float | None, min_confidence: float
) -> tuple[bool, str]:
    """jev may rule on borderline or warn cases. A significant fail needs the confidence bar."""
    if new == mv.verdict:
        return True, ""
    if mv.borderline or mv.verdict == "warn":
        return True, ""
    improving = _RANK[new] < _RANK[mv.verdict]
    if mv.verdict == "fail" and not mv.borderline and improving:
        if confidence is not None and confidence >= min_confidence:
            return True, ""
        shown = "missing" if confidence is None else f"{confidence:.2f}"
        return False, (
            f"jev kept the stats fail on {mv.metric}: overturning a significant fail needs "
            f"confidence ≥ {min_confidence:.2f} (got {shown})"
        )
    if mv.verdict == "pass" and not mv.borderline:
        return False, (
            f"jev did not change {mv.metric}: the stats rule passed and the result is not borderline"
        )
    return True, ""


def merge_decision(
    stats: GateResult,
    decision: dict[str, Any],
    payload: dict[str, Any],
    *,
    cached: bool,
    min_confidence: float = 0.9,
) -> GateResult:
    overall = decision.get("overall") or {}
    by_metric = decision.get("metrics") or {}
    if isinstance(by_metric, list):
        by_metric = {d.get("metric"): d for d in by_metric if isinstance(d, dict)}
    notes = list(stats.notes)
    merged: list[MetricVerdict] = []
    for mv in stats.metrics:
        d = by_metric.get(mv.metric)
        if not isinstance(d, dict):
            merged.append(mv)
            continue
        verdict = _verdict(d.get("verdict"))
        if verdict == "fail" and not mv.gated:
            verdict = "warn"
        conf = _confidence(d.get("confidence"))
        allowed, why = _allow_metric_change(mv, verdict, conf, min_confidence)
        if not allowed:
            notes.append(why)
            merged.append(mv)
            continue
        if verdict != mv.verdict:
            notes.append(f"jev overrode the stats rule on {mv.metric}: {mv.verdict} → {verdict}")
        cited_ids = [str(c) for c in d.get("cited_cases") or []]
        lookup = {c["case_id"]: c for c in payload["per_case_deltas"].get(mv.metric, [])}
        cited = [CaseDelta(**lookup[c]) for c in cited_ids if c in lookup] or mv.cited_cases
        merged.append(
            mv.model_copy(
                update={
                    "verdict": verdict,
                    "confidence": conf,
                    "reasoning": f"{d.get('reasoning', '').strip()} [stats: {mv.reasoning}]".strip(),
                    "cited_cases": cited,
                }
            )
        )
    ceiling = worst_verdict(m.verdict for m in merged)
    claimed = _verdict(overall.get("verdict")) if overall.get("verdict") else ceiling
    if _RANK[claimed] < _RANK[ceiling]:
        notes.append(
            f"jev overall {claimed} raised to {ceiling}: the overall verdict cannot be better "
            "than the per-metric verdicts"
        )
        claimed = ceiling
    if stats.infra and _RANK[claimed] < _RANK[stats.verdict]:
        notes.append("jev cannot clear an infra error")
        claimed = stats.verdict
    if stats.stats_verdict == "pass" and not stats.borderline and _RANK[claimed] > _RANK["pass"]:
        notes.append("jev did not change the overall pass: the result is not borderline")
        claimed = "pass"
    overall_conf = _confidence(overall.get("confidence"))
    if cached:
        notes.append("jev decision served from cache (identical stats input)")
    return stats.model_copy(
        update={
            "verdict": claimed,
            "decider": "jev",
            "confidence": overall_conf,
            "reasoning": str(overall.get("reasoning") or stats.reasoning),
            "metrics": merged,
            "notes": notes,
        }
    )


class JevGate:
    def __init__(
        self,
        *,
        api_key: str | None = None,
        base_url: str = OPENROUTER_URL,
        cache_dir: str | Path | None = None,
        timeout: float = 15.0,
        client: httpx.Client | None = None,
        stats: StatsGate | None = None,
    ) -> None:
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.cache = JsonCache(cache_dir or DEFAULT_CACHE_DIR / "jev")
        self.timeout = timeout
        self.client = client
        self.stats = stats or StatsGate()

    def _call(self, payload: dict[str, Any], model: str, key: str) -> dict[str, Any]:
        from ..llm import parse_json

        body = {
            "model": model,
            "temperature": 0,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": json.dumps(payload)},
            ],
        }
        headers = {"Authorization": f"Bearer {key}", "X-Title": "evalbot"}
        client = self.client or httpx.Client(timeout=self.timeout)
        try:
            r = client.post(f"{self.base_url}/chat/completions", json=body, headers=headers)
            r.raise_for_status()
            content = r.json()["choices"][0]["message"]["content"]
        finally:
            if self.client is None:
                client.close()
        return parse_json(content)

    def decide(
        self,
        base: list[RunResult],
        pr: list[RunResult],
        cfg: GateConfig,
        *,
        metrics: list[str] | None = None,
        seed: int = 0,
    ) -> GateResult:
        result = self.stats.decide(base, pr, cfg, metrics=metrics, seed=seed)
        key = _openrouter_key(self.api_key)
        if not _jev_requested(cfg):
            if cfg.decider == "auto" and key:
                note = (
                    "jev is not the decider (gate.decider=auto). OPENROUTER_API_KEY is set but does not "
                    "select jev, because judges use that key too. Set gate.decider to jev or EVALBOT_JEV=1. "
                    "The stats rule decided."
                )
                return result.model_copy(update={"notes": [*result.notes, note]})
            return result
        if result.infra:
            note = "jev skipped: the stats gate reported an infra error; the stats rule stands"
            return result.model_copy(update={"notes": [*result.notes, note]})
        if not key:
            note = "jev was selected but no API key was set (OPENROUTER_API_KEY); the stats rule decided"
            return result.model_copy(update={"notes": [*result.notes, note]})
        payload = build_payload(result, base, pr, cfg)
        h = decision_cache_key(cfg.jev_model, payload)
        cached = self.cache.get(h)
        try:
            decision = cached or self._call(payload, cfg.jev_model, key)
            merged = merge_decision(
                result,
                decision,
                payload,
                cached=cached is not None,
                min_confidence=cfg.jev_override_confidence,
            )
        except Exception as e:
            note = f"jev call failed ({type(e).__name__}: {str(e)[:160]}); the stats rule decided"
            return result.model_copy(update={"notes": [*result.notes, note]})
        if cached is None:
            self.cache.put(h, decision)
        return merged


def decide(
    base: list[RunResult],
    pr: list[RunResult],
    cfg: GateConfig,
    *,
    metrics: list[str] | None = None,
    seed: int = 0,
) -> GateResult:
    return JevGate().decide(base, pr, cfg, metrics=metrics, seed=seed)
