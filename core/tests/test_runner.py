from __future__ import annotations

from types import TracebackType
from typing import Self

from evalcore.judges import JudgeError
from evalcore.models import Assertion, Case, Context, GraderSpec, Response
from evalcore.runner import RunOptions, run_suite

from helpers import make_suite

CTX = "Annual plans can be refunded within 30 days of purchase. Monthly plans are not refundable."


class FakeAdapter:
    def __init__(self, answers: dict[str, Response]) -> None:
        self.answers = answers
        self.calls = 0

    async def call(self, case: Case) -> Response:
        self.calls += 1
        return self.answers[case.id]

    async def aclose(self) -> None:
        return None

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None
    ) -> None:
        return None

    def describe(self) -> str:
        return "fake"


def cases() -> list[Case]:
    return [
        Case(
            id="refund",
            input="What's the refund window for annual plans?",
            reference="Annual plans can be refunded within 30 days of purchase.",
        ),
        Case(id="oos", input="What's the weather in Denver?", expect="refuse", origin="out_of_scope"),
        Case(
            id="json", input="Order 123 status as JSON", assert_=[Assertion(type="contains", value="status")]
        ),
    ]


async def test_run_suite_scores_every_metric() -> None:
    adapter = FakeAdapter(
        {
            "refund": Response(
                answer="Annual plans can be refunded within 30 days of purchase.",
                contexts=[Context(text=CTX)],
                latency_ms=40,
            ),
            "oos": Response(answer="I couldn't find that in the documentation.", contexts=[], latency_ms=30),
            "json": Response(answer='{"status": "shipped"}', contexts=[Context(text=CTX)], latency_ms=35),
        }
    )
    run = await run_suite(make_suite(cases()), RunOptions(label="t"), adapter=adapter)
    assert adapter.calls == 3
    assert run.judge_model == "offline"
    assert run.target == "fake"
    by = {c.case_id: c for c in run.cases}
    assert by["refund"].scores["faithfulness"].value == 1.0
    assert by["refund"].scores["correctness"].value == 1.0
    assert by["refund"].scores["context_recall"].value == 1.0
    assert by["oos"].scores["refusal"].value == 1.0
    assert "correctness" not in by["oos"].scores
    assert by["json"].scores["assertions"].value == 1.0
    summary = run.summary(make_suite(cases()).effective_metrics())
    assert summary["latency_p50_ms"] == 35.0
    assert summary["errors"] == 0


async def test_target_errors_score_zero_and_judge_errors_are_recorded() -> None:
    adapter = FakeAdapter(
        {
            "refund": Response(error="HTTP 500: boom", status_code=500),
            "oos": Response(answer="Sunny.", contexts=[]),
            "json": Response(answer="nope", contexts=[]),
        }
    )
    suite = make_suite(cases())
    suite.graders = [GraderSpec(name="tone", type="label_model", labels=["ok", "bad"], passing_labels=["ok"])]
    run = await run_suite(suite, adapter=adapter)
    by = {c.case_id: c for c in run.cases}
    assert by["refund"].scores["correctness"].value == 0.0
    assert by["oos"].scores["refusal"].value == 0.0
    assert "tone" in by["json"].judge_errors and "needs an LLM judge" in by["json"].judge_errors["tone"]


async def test_multi_grader_from_named_assertions_and_replayed_grades() -> None:
    case = Case(
        id="c1",
        input="2+2?",
        assert_=[
            Assertion(type="equals", value="4", name="exact"),
            Assertion(type="contains", value="4", name="loose"),
        ],
        meta={"x-openai": {"recorded_results": {"judge": {"score": 1.0, "passed": True}}}},
    )
    graders = [
        GraderSpec(name="judge", type="label_model", labels=["yes", "no"], passing_labels=["yes"]),
        GraderSpec(
            name="combo",
            type="multi",
            inputs=["exact", "loose", "judge"],
            calculate_output="(exact + loose + judge) / 3",
        ),
    ]
    suite = make_suite([case], metrics=["assertions", "judge", "combo"], graders=graders)
    adapter = FakeAdapter({"c1": Response(answer="4", replayed=True)})
    run = await run_suite(suite, adapter=adapter)
    scores = run.cases[0].scores
    assert scores["judge"].judge == "replay" and scores["judge"].value == 1.0
    assert scores["combo"].value == 1.0
    assert not run.cases[0].judge_errors


def test_judge_error_type() -> None:
    assert issubclass(JudgeError, Exception)
