from __future__ import annotations

import asyncio
import time

import pytest

from evalcore.judges.assertions import AssertionsJudge, check, named_scores
from evalcore.judges.base import Judge
from evalcore.models import Assertion, Case, Response

_SCHEMA = {
    "type": "object",
    "properties": {"ok": {"type": "boolean"}, "days": {"type": "integer"}},
    "required": ["ok"],
}


def test_each_assertion_type_pass_and_fail() -> None:
    cases: list[tuple[Assertion, str, bool]] = [
        (Assertion(type="contains", value="30 days"), "within 30 days", True),
        (Assertion(type="contains", value="30 days"), "within 60 days", False),
        (Assertion(type="contains_ci", value="30 DAYS"), "within 30 days", True),
        (Assertion(type="contains_ci", value="30 days"), "within 60 days", False),
        (Assertion(type="not_contains", value="refund"), "within 30 days", True),
        (Assertion(type="not_contains", value="30 days"), "within 30 days", False),
        (Assertion(type="equals", value="  within 30 days  "), "within 30 days", True),
        (Assertion(type="equals", value="30 days"), "within 30 days", False),
        (Assertion(type="not_equals", value="60 days"), "within 30 days", True),
        (Assertion(type="not_equals", value="  within 30 days "), "within 30 days", False),
        (Assertion(type="regex", pattern=r"30\s+days"), "within 30 days", True),
        (Assertion(type="regex", pattern="refund"), "within 30 days", False),
        (Assertion(type="json_schema", schema_=_SCHEMA), '{"ok": true}', True),
        (Assertion(type="json_schema", schema_=_SCHEMA), '{"ok": "nope"}', False),
        (Assertion(type="similarity", value="hello"), "hallo", True),
        (Assertion(type="similarity", value="abcdef"), "abcxyz", False),
    ]
    for assertion, answer, passed in cases:
        outcome = check(assertion, answer)
        assert outcome.passed is passed, assertion.type
        assert outcome.skipped is False
        if assertion.type in {"similarity", "python"}:
            continue
        assert outcome.score == (1.0 if passed else 0.0)


def test_contains_failure_detail() -> None:
    outcome = check(Assertion(type="contains", value="30 days"), "nope")
    assert outcome.detail == "expected to contain '30 days'"


def test_regex_dotall_and_invalid() -> None:
    assert check(Assertion(type="regex", pattern="a.b"), "a\nb").passed is True
    outcome = check(Assertion(type="regex", pattern="("), "abc")
    assert outcome.passed is False
    assert outcome.score == 0.0
    assert "invalid regex" in outcome.detail


def test_missing_required_fields_do_not_raise() -> None:
    for assertion in (
        Assertion(type="contains"),
        Assertion(type="contains_ci"),
        Assertion(type="not_contains"),
        Assertion(type="equals"),
        Assertion(type="not_equals"),
        Assertion(type="regex"),
        Assertion(type="json_schema"),
    ):
        outcome = check(assertion, "anything")
        assert outcome.passed is False
        assert outcome.score == 0.0
        assert "requires" in outcome.detail


def test_json_schema_fenced_prose_and_invalid() -> None:
    fenced = 'Here you go:\n```json\n{"ok": true, "days": 30}\n```\nThat\'s the policy.'
    assert check(Assertion(type="json_schema", schema_=_SCHEMA), fenced).passed is True
    prose = 'The policy is {"ok": true, "msg": "use {braces}"} thanks.'
    assert check(Assertion(type="json_schema", schema_=_SCHEMA), prose).passed is True
    invalid = check(Assertion(type="json_schema", schema_=_SCHEMA), "definitely not json")
    assert invalid.passed is False
    assert invalid.detail == "answer is not JSON"
    wrong = check(Assertion(type="json_schema", schema_=_SCHEMA), '```json\n{"ok": "nope"}\n```')
    assert wrong.passed is False
    assert wrong.detail == "'nope' is not of type 'boolean'"


def test_similarity_score_is_raw_and_thresholded() -> None:
    passed = check(
        Assertion(type="similarity", metric="cosine", value="alpha beta delta"), "alpha beta gamma"
    )
    assert passed.passed is False  # 2/3 < default 0.8
    assert passed.score == pytest.approx(2 / 3)
    custom = check(
        Assertion(type="similarity", metric="cosine", value="alpha beta delta", threshold=0.5),
        "alpha beta gamma",
    )
    assert custom.passed is True
    assert custom.score == pytest.approx(2 / 3)
    identical = check(Assertion(type="similarity", value="hello"), "hello")
    assert identical.passed is True
    assert identical.score == 1.0


def test_python_skipped_passed_failed_and_sandbox_error() -> None:
    assertion = Assertion(type="python", source="def grade(sample, item):\n    return 0.7\n")
    skipped = check(assertion, "answer")
    assert skipped.skipped is True
    assert skipped.passed is False
    assert skipped.score == 0.0
    assert skipped.detail == "python assertion skipped: re-run with --allow-python"

    ok = Assertion(
        type="python",
        source=(
            "def grade(sample, item):\n"
            "    return 1.0 if sample.get('output_text') == 'ok' and item.get('k') == 1 else 0.0\n"
        ),
        threshold=1.0,
    )
    passed = check(ok, "ok", allow_python=True, item={"k": 1})
    assert passed.passed is True
    assert passed.score == 1.0

    low = check(assertion, "answer", allow_python=True)
    assert low.passed is False
    assert low.score == pytest.approx(0.7)

    clipped = check(
        Assertion(type="python", source="def grade(sample, item):\n    return 2.5\n"),
        "answer",
        allow_python=True,
    )
    assert clipped.score == 1.0
    assert clipped.passed is True

    negative = check(
        Assertion(type="python", source="def grade(sample, item):\n    return -3\n"),
        "answer",
        allow_python=True,
    )
    assert negative.score == 0.0
    assert negative.passed is False

    broken = check(
        Assertion(type="python", source="def grade(sample, item):\n    raise RuntimeError('nope')\n"),
        "answer",
        allow_python=True,
    )
    assert broken.passed is False
    assert broken.score == 0.0
    assert broken.skipped is False
    assert "nope" in broken.detail


def _case(*assertions: Assertion) -> Case:
    return Case(id="c", input="q", assert_=list(assertions))


async def test_judge_two_of_three() -> None:
    case = _case(
        Assertion(type="contains", value="30 days"),
        Assertion(type="equals", value="within 30 days"),
        Assertion(type="regex", pattern="refund"),
    )
    score = await AssertionsJudge().score(case, Response(answer="within 30 days"))
    assert score is not None
    assert score.value == pytest.approx(2 / 3)
    assert round(score.value, 3) == 0.667
    assert score.samples == [score.value]
    assert score.judge == "deterministic"
    assert score.reasoning == "regex: expected a match for 'refund'"


async def test_judge_all_passed_reasoning() -> None:
    case = _case(Assertion(type="contains", value="yes"), Assertion(type="not_contains", value="no"))
    score = await AssertionsJudge().score(case, Response(answer="yes"))
    assert score is not None
    assert score.value == 1.0
    assert score.reasoning == "all 2 assertions passed"


async def test_skipped_python_is_excluded() -> None:
    case = _case(
        Assertion(type="contains", value="yes"),
        Assertion(type="contains", value="no"),
        Assertion(type="python", source="def grade(sample, item):\n    return 0\n"),
    )
    score = await AssertionsJudge().score(case, Response(answer="yes"))
    assert score is not None
    assert score.value == 0.5
    assert "python" not in score.reasoning
    assert score.reasoning.startswith("contains:")


async def test_all_skipped_and_empty_and_target_error() -> None:
    python_only = _case(Assertion(type="python", source="def grade(sample, item):\n    return 1\n"))
    assert await AssertionsJudge().score(python_only, Response(answer="x")) is None
    empty = Case(id="c", input="q")
    assert await AssertionsJudge().score(empty, Response(answer="yes", error="boom")) is None
    errored = await AssertionsJudge().score(python_only, Response(answer="yes", error="connection reset"))
    # python-only with an error still has assertions, so the target error wins over "all skipped".
    assert errored is not None
    assert errored.value == 0.0
    assert errored.samples == [0.0]
    assert errored.reasoning == "target error: connection reset"
    assert errored.judge == "deterministic"
    would_pass = _case(Assertion(type="contains", value="yes"))
    failed = await AssertionsJudge().score(would_pass, Response(answer="yes", error="timeout"))
    assert failed is not None
    assert failed.value == 0.0
    assert failed.samples == [0.0]


async def test_python_runs_off_the_event_loop() -> None:
    source = "import time\ndef grade(sample, item):\n    time.sleep(0.4)\n    return 1\n"
    case = _case(Assertion(type="python", source=source))
    started = time.perf_counter()

    async def tick() -> float:
        await asyncio.sleep(0.05)
        return time.perf_counter() - started

    score_task = asyncio.create_task(AssertionsJudge(allow_python=True).score(case, Response(answer="x")))
    ticked = await tick()
    score = await score_task
    assert ticked < 0.25
    assert score is not None
    assert score.value == 1.0


def test_named_scores_average_and_skip() -> None:
    case = _case(
        Assertion(type="contains", value="yes", name="hit"),
        Assertion(type="contains", value="no", name="hit"),
        Assertion(type="contains", value="please", name="other"),
        Assertion(type="equals", value="yes please"),
        Assertion(type="python", source="def grade(sample, item):\n    return 1\n", name="py"),
    )
    scores = named_scores(case, Response(answer="yes please"))
    assert scores["hit"] == 0.5
    assert scores["other"] == 1.0
    assert "py" not in scores
    assert set(scores) == {"hit", "other"}
    sim = _case(Assertion(type="similarity", metric="cosine", value="alpha beta delta", name="sim"))
    assert named_scores(sim, Response(answer="alpha beta gamma"))["sim"] == pytest.approx(2 / 3)

    clipped = _case(Assertion(type="python", source="def grade(sample, item):\n    return 1.4\n", name="py"))
    assert named_scores(clipped, Response(answer="x"), allow_python=True) == {"py": 1.0}


def test_judge_protocol() -> None:
    judge = AssertionsJudge()
    assert isinstance(judge, Judge)
    assert judge.name == "assertions"
    assert judge.version == "v1"
