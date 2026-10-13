"""Paired percentile bootstrap over per-case deltas."""

from __future__ import annotations

from collections.abc import Callable, Sequence

import numpy as np


def paired_bootstrap_ci(
    deltas: np.ndarray | Sequence[float],
    *,
    n_boot: int = 2000,
    alpha: float = 0.05,
    seed: int = 0,
    stat: Callable[[np.ndarray], np.ndarray] | None = None,
) -> tuple[float, float]:
    """Percentile CI for a statistic of paired per-case deltas.

    Resamples are drawn with ``numpy.random.default_rng(seed)`` as an
    ``(n_boot, n)`` index matrix. ``stat`` receives that resampled matrix and
    must reduce axis 1 (the default statistic is the mean). Returns the
    ``[100·α/2, 100·(1−α/2)]`` percentiles. An empty sample is ``(0, 0)``; a
    single observation is the degenerate interval ``(d, d)``.
    """
    arr = np.asarray(deltas, dtype=float).reshape(-1)
    n = int(arr.size)
    if n == 0:
        return (0.0, 0.0)
    if n == 1:
        point = float(arr[0])
        return (point, point)
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, n, size=(n_boot, n))
    samples = arr[idx]
    reduced = samples.mean(axis=1) if stat is None else np.asarray(stat(samples), dtype=float)
    low_q = 100.0 * alpha / 2.0
    high_q = 100.0 * (1.0 - alpha / 2.0)
    lo, hi = np.percentile(reduced, [low_q, high_q])
    return (float(lo), float(hi))
