"""Paired statistical regression gate."""

from .bootstrap import paired_bootstrap_ci
from .gate import StatsGate, worst_verdict
from .noise import noise_stats

__all__ = ["StatsGate", "noise_stats", "paired_bootstrap_ci", "worst_verdict"]
