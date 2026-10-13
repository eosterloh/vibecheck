"""Noise floor from repeated baseline runs and judge self-consistency."""

from __future__ import annotations

import math
from collections.abc import Collection

import numpy as np

from ..models import NoiseStats, RunResult


def noise_stats(
    base_runs: list[RunResult],
    metric: str,
    case_ids: Collection[str] | None = None,
) -> NoiseStats:
    """σ from baseline run-to-run scatter plus judge sample noise.

    ``run_sd`` is the sample SD (ddof=1) of per-run means over the paired case
    set (0 when fewer than two runs). ``judge_sd`` is the mean, across baseline
    runs, of the mean per-case sample SD, divided by ``sqrt(n_cases)``.
    ``floor = 2 · sqrt(run_sd² + judge_sd²)``.
    """
    if case_ids is None:
        sets = [set(run.values(metric)) for run in base_runs]
        ids = set.intersection(*sets) if sets else set()
    else:
        ids = set(case_ids)
    n_cases = len(ids)
    run_means: list[float] = []
    mean_sample_sds: list[float] = []
    for run in base_runs:
        vals = run.values(metric)
        chosen = [vals[cid] for cid in ids if cid in vals]
        run_means.append(sum(chosen) / len(chosen) if chosen else 0.0)
        sds = run.sample_sds(metric)
        sd_vals = [sds[cid] for cid in ids if cid in sds]
        mean_sample_sds.append(sum(sd_vals) / len(sd_vals) if sd_vals else 0.0)
    run_sd = 0.0 if len(run_means) < 2 else float(np.std(np.asarray(run_means, dtype=float), ddof=1))
    avg_sample_sd = sum(mean_sample_sds) / len(mean_sample_sds) if mean_sample_sds else 0.0
    judge_sd = avg_sample_sd / math.sqrt(n_cases) if n_cases else 0.0
    sigma = math.sqrt(run_sd**2 + judge_sd**2)
    return NoiseStats(
        run_means=run_means,
        run_sd=run_sd,
        judge_sd=judge_sd,
        sigma=sigma,
        floor=2.0 * sigma,
    )
