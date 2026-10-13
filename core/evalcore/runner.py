"""Run a suite once: call the target per case (bounded concurrency, retries in the adapter), judge, collect."""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime

from . import llm
from .adapters import make_adapter
from .adapters.base import Adapter
from .cache import JudgeCache
from .judges import Judge, JudgeError, build_judges, compute_multi
from .models import Case, CaseResult, GraderSpec, HttpTarget, Response, RunResult, Score, Suite
from .suite_io import suite_hash

Progress = Callable[[int, int], None]


@dataclass
class RunOptions:
    judge_model: str | None = None
    samples: int | None = None
    concurrency: int | None = None
    target_url: str | None = None
    allow_python: bool = False
    label: str = "run"
    cache: JudgeCache | None = None
    notes: list[str] = field(default_factory=list)


def effective_target(suite: Suite, opts: RunOptions) -> Suite:
    target = suite.target
    updates: dict[str, object] = {}
    if opts.target_url:
        if isinstance(target, HttpTarget):
            updates["url"] = opts.target_url
        else:
            opts.notes.append("--target-url ignored: target kind is model_prompt")
    if opts.concurrency:
        updates["concurrency"] = opts.concurrency
    if updates:
        return suite.model_copy(update={"target": target.model_copy(update=updates)})
    return suite


def resolve_judge(suite: Suite, opts: RunOptions) -> str:
    return llm.resolve_model(opts.judge_model or suite.judge.model)


async def judge_case(
    case: Case,
    resp: Response,
    judges: dict[str, Judge],
    multi: list[GraderSpec],
    sem: asyncio.Semaphore,
    *,
    k: int,
    allow_python: bool = False,
) -> tuple[dict[str, Score], dict[str, str]]:
    from .judges.assertions import named_scores

    scores: dict[str, Score] = {}
    errors: dict[str, str] = {}

    async def one(metric: str, judge: Judge) -> None:
        async with sem:
            try:
                s = await judge.score(case, resp, k=k)
            except JudgeError as e:
                errors[metric] = str(e)
                return
            except Exception as e:  # a broken judge must not sink the whole run
                errors[metric] = f"{type(e).__name__}: {e}"
                return
        if s is not None:
            scores[metric] = s

    await asyncio.gather(*(one(m, j) for m, j in judges.items()))
    if multi:
        values = {name: s.value for name, s in scores.items()}
        if not resp.error:
            values.update(named_scores(case, resp, allow_python=allow_python))
        for spec in multi:
            try:
                ms = compute_multi(spec, values)
            except JudgeError as e:
                errors[spec.name] = str(e)
                continue
            if ms is not None:
                scores[spec.name] = ms
    order = [*judges, *(s.name for s in multi)]
    return {m: scores[m] for m in order if m in scores}, errors


async def run_suite(
    suite: Suite,
    opts: RunOptions | None = None,
    *,
    adapter: Adapter | None = None,
    progress: Progress | None = None,
) -> RunResult:
    opts = opts or RunOptions()
    suite = effective_target(suite, opts)
    judge_model = resolve_judge(suite, opts)
    k = 1 if judge_model == llm.OFFLINE else (opts.samples or suite.judge.samples)
    judges = build_judges(suite, judge_model, cache=opts.cache, allow_python=opts.allow_python)
    multi = [g for g in suite.graders if g.type == "multi"]
    sem = asyncio.Semaphore(max(1, suite.judge.concurrency))
    target_adapter = adapter or make_adapter(suite.target)
    started = datetime.now(UTC)
    t0 = time.perf_counter()
    done = 0

    async def run_case(case: Case) -> CaseResult:
        nonlocal done
        resp = await target_adapter.call(case)
        scores, errors = await judge_case(case, resp, judges, multi, sem, k=k, allow_python=opts.allow_python)
        done += 1
        if progress:
            progress(done, len(suite.cases))
        return CaseResult(
            case_id=case.id,
            origin=case.origin,
            expect=case.expect,
            response=resp,
            scores=scores,
            judge_errors=errors,
        )

    if adapter is None:
        async with target_adapter:
            results = await asyncio.gather(*(run_case(c) for c in suite.cases))
    else:
        results = await asyncio.gather(*(run_case(c) for c in suite.cases))
    wall = time.perf_counter() - t0
    cost = sum(s.cost_usd for r in results for s in r.scores.values())
    return RunResult(
        run_id=f"{opts.label}-{started.strftime('%Y%m%dT%H%M%S')}-{uuid.uuid4().hex[:6]}",
        suite_name=suite.name,
        suite_hash=suite_hash(suite),
        target=target_adapter.describe(),
        label=opts.label,
        started_at=started,
        wall_time_s=round(wall, 3),
        judge_model=judge_model,
        cost_usd=round(cost, 6),
        cases=list(results),
    )


async def run_repeated(
    suite: Suite, opts: RunOptions, runs: int, *, progress: Callable[[int, int, int], None] | None = None
) -> list[RunResult]:
    """Sequential runs so concurrent load from one run does not skew another run's latency."""
    out = []
    for i in range(runs):
        cb: Progress | None = None
        if progress:
            cb = lambda d, t, i=i: progress(i + 1, d, t)  # noqa: E731
        out.append(await run_suite(suite, opts, progress=cb))
    return out
