"""Stop a run once the remaining budget is spent. A partial run cannot be reported as a pass."""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from evalcore.models import CaseResult, RunResult, Suite
from evalcore.runner import RunOptions, run_suite

Runner = Callable[[Suite, RunOptions], Awaitable[RunResult]]

# A cheap judge call is on the order of a couple of cents. Used only to decide whether to sample.
ESTIMATE_PER_CASE_USD = 0.02


def sample_size(case_count: int, remaining_usd: float) -> int | None:
    """How many cases to run when a full pass would exceed the remaining budget. None means run all."""
    if remaining_usd <= 0 or case_count <= 0:
        return None
    full = ESTIMATE_PER_CASE_USD * case_count
    if remaining_usd >= full:
        return None
    return max(5, min(case_count, int(remaining_usd / ESTIMATE_PER_CASE_USD)))


async def run_within_budget(
    suite: Suite,
    opts: RunOptions,
    remaining_usd: float,
    *,
    chunk: int = 8,
    runner: Runner = run_suite,
) -> tuple[RunResult, bool]:
    """Run case chunks until `remaining_usd` is spent. The flag is true when later chunks were skipped."""
    spent = 0.0
    collected: list[CaseResult] = []
    first: RunResult | None = None
    stopped = False
    cases = list(suite.cases)
    for start in range(0, len(cases), chunk):
        if first is not None and spent >= remaining_usd:
            stopped = True
            break
        partial = suite.model_copy(update={"cases": cases[start : start + chunk]})
        result = await runner(partial, opts)
        if first is None:
            first = result
        collected.extend(result.cases)
        spent += result.cost_usd
    if first is None:
        raise RuntimeError("suite has no cases")
    merged = first.model_copy(update={"cases": collected, "cost_usd": round(spent, 6)})
    return merged, stopped
