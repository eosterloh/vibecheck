"""Cost controls that must not turn a partial run into a pass."""

from __future__ import annotations

import random
from collections import defaultdict

from .models import Case


def stratified_subset(cases: list[Case], n: int, *, seed: int = 0) -> list[Case]:
    """Keep a spread of origins, then fill. n < 1 returns an empty list."""
    if n <= 0:
        return []
    if n >= len(cases):
        return list(cases)
    buckets: dict[str, list[Case]] = defaultdict(list)
    for case in cases:
        buckets[case.origin].append(case)
    rng = random.Random(seed)
    for bucket in buckets.values():
        rng.shuffle(bucket)
    chosen: list[Case] = []
    origins = sorted(buckets)
    while len(chosen) < n and any(buckets.values()):
        for origin in origins:
            bucket = buckets[origin]
            if bucket and len(chosen) < n:
                chosen.append(bucket.pop())
    return chosen


def unsampled_verdict(verdict: str) -> str:
    """A partial sample must not be reported as a pass."""
    if verdict == "pass":
        return "warn"
    return verdict


def sample_note(kept: int, total: int) -> str:
    return (
        f"Scored a stratified sample of {kept} of {total} cases because of the budget cap. "
        "A sample is not a full gate, so this cannot pass."
    )
