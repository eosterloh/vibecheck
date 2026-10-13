from __future__ import annotations

import numpy as np

from evalcore.stats import paired_bootstrap_ci


def test_empty_and_singleton() -> None:
    assert paired_bootstrap_ci([]) == (0.0, 0.0)
    assert paired_bootstrap_ci(np.array([])) == (0.0, 0.0)
    assert paired_bootstrap_ci([1.25]) == (1.25, 1.25)


def test_seed_is_deterministic_and_ci_brackets_the_mean() -> None:
    deltas = [0.1, -0.2, 0.05, 0.0, -0.1, 0.3, -0.05, 0.15, 0.02, -0.08]
    first = paired_bootstrap_ci(deltas, n_boot=1000, alpha=0.05, seed=7)
    second = paired_bootstrap_ci(deltas, n_boot=1000, alpha=0.05, seed=7)
    assert first == second
    lo, hi = first
    mean = sum(deltas) / len(deltas)
    assert lo <= mean <= hi
    assert lo >= min(deltas)
    assert hi <= max(deltas)


def test_smaller_alpha_widens_the_percentile_interval() -> None:
    deltas = [-0.30] * 8 + [0.08] * 16
    narrow = paired_bootstrap_ci(deltas, n_boot=2000, alpha=0.05, seed=0)
    wide = paired_bootstrap_ci(deltas, n_boot=2000, alpha=0.05 / 3, seed=0)
    assert wide[0] < narrow[0]
    assert wide[1] > narrow[1]


def test_custom_stat_reduces_axis_one() -> None:
    def median(samples: np.ndarray) -> np.ndarray:
        return np.median(samples, axis=1)

    data = [1.0, 2.0, 3.0, 4.0, 100.0]
    lo, hi = paired_bootstrap_ci(data, n_boot=800, seed=0, stat=median)
    mean_lo, mean_hi = paired_bootstrap_ci(data, n_boot=800, seed=0)
    assert lo <= 3.0 <= hi
    assert (lo, hi) != (mean_lo, mean_hi)
    assert lo >= 1.0
