from __future__ import annotations

from evalcore.models import Case, CaseResult, Context, HttpTarget, Response, RunResult, Score, Suite


def make_suite(cases: list[Case] | None = None, **kw: object) -> Suite:
    cases = cases or [
        Case(
            id="refund",
            input="What's the refund window for annual plans?",
            reference="30 days from purchase.",
        ),
        Case(id="oos", input="What's the weather in Denver?", expect="refuse", origin="out_of_scope"),
    ]
    return Suite(
        name="test-suite",
        target=HttpTarget(url="${EVAL_TARGET_URL}", contexts_path="$.sources[*].text"),
        cases=cases,
        **kw,  # type: ignore[arg-type]
    )


def make_run(
    scores: dict[str, dict[str, float]],
    *,
    latency: dict[str, float] | None = None,
    label: str = "run",
    suite_hash: str = "h1",
) -> RunResult:
    """scores: metric -> case_id -> value."""
    case_ids = sorted({cid for per in scores.values() for cid in per} | set(latency or {}))
    cases = []
    for cid in case_ids:
        cases.append(
            CaseResult(
                case_id=cid,
                response=Response(
                    answer="a", contexts=[Context(text="c")], latency_ms=(latency or {}).get(cid, 50.0)
                ),
                scores={m: Score(value=v[cid], samples=[v[cid]]) for m, v in scores.items() if cid in v},
            )
        )
    return RunResult(
        run_id=f"{label}-x",
        suite_name="test-suite",
        suite_hash=suite_hash,
        target="POST x",
        label=label,
        cases=cases,
    )
