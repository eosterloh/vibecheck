"""Deterministic assertions: string checks, JSON Schema, similarity, and opt-in python graders."""

from __future__ import annotations

import asyncio
import json
import re
from dataclasses import dataclass
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError

from ..models import Assertion, Case, Response, Score
from .sandbox import SandboxError, run_python_grader
from .similarity import UnsupportedMetricError, similarity

_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.IGNORECASE | re.DOTALL)
_DEFAULT_SIMILARITY = 0.8
_DEFAULT_PYTHON = 1.0


@dataclass
class AssertionOutcome:
    passed: bool
    score: float
    detail: str
    skipped: bool = False


def check(
    assertion: Assertion,
    answer: str,
    *,
    allow_python: bool = False,
    item: dict[str, Any] | None = None,
) -> AssertionOutcome:
    """Evaluate one assertion. Never raises: bad input and grader failures are failed outcomes."""
    try:
        return _check(assertion, answer, allow_python=allow_python, item=item)
    except Exception as exc:
        return AssertionOutcome(passed=False, score=0.0, detail=f"{assertion.type} check failed: {exc}")


class AssertionsJudge:
    """Fraction of deterministic assertions that passed. Python graders are opt-in."""

    name = "assertions"
    version = "v1"

    def __init__(self, *, allow_python: bool = False) -> None:
        self.allow_python = allow_python

    async def score(self, case: Case, resp: Response, *, k: int = 2) -> Score | None:
        del k
        if not case.assert_:
            return None
        if resp.error:
            return Score(
                value=0.0,
                samples=[0.0],
                reasoning=f"target error: {resp.error}",
                judge="deterministic",
            )
        pairs = await _evaluate(case, resp.answer, allow_python=self.allow_python)
        kept = [(assertion, outcome) for assertion, outcome in pairs if not outcome.skipped]
        if not kept:
            return None
        value = sum(1.0 for _, outcome in kept if outcome.passed) / len(kept)
        failed = [(assertion, outcome) for assertion, outcome in kept if not outcome.passed]
        if not failed:
            reasoning = f"all {len(kept)} assertions passed"
        else:
            reasoning = "; ".join(f"{assertion.type}: {outcome.detail}" for assertion, outcome in failed)
        return Score(value=value, samples=[value], reasoning=reasoning, judge="deterministic")


def named_scores(case: Case, resp: Response, *, allow_python: bool = False) -> dict[str, float]:
    """Scores for named assertions (imported grader names). Duplicate names are averaged.

    Skipped python assertions are omitted. String checks contribute 1 or 0, similarity contributes
    its raw value, and python contributes the clipped grader score.
    """
    buckets: dict[str, list[float]] = {}
    for assertion in case.assert_:
        if not assertion.name:
            continue
        outcome = check(assertion, resp.answer, allow_python=allow_python, item=case.vars)
        if outcome.skipped:
            continue
        buckets.setdefault(assertion.name, []).append(outcome.score)
    return {name: sum(values) / len(values) for name, values in buckets.items()}


async def _evaluate(
    case: Case, answer: str, *, allow_python: bool
) -> list[tuple[Assertion, AssertionOutcome]]:
    async def one(assertion: Assertion) -> tuple[Assertion, AssertionOutcome]:
        if assertion.type == "python":
            outcome = await asyncio.to_thread(
                check, assertion, answer, allow_python=allow_python, item=case.vars
            )
        else:
            outcome = check(assertion, answer, allow_python=allow_python, item=case.vars)
        return assertion, outcome

    return list(await asyncio.gather(*(one(assertion) for assertion in case.assert_)))


def _check(
    assertion: Assertion,
    answer: str,
    *,
    allow_python: bool,
    item: dict[str, Any] | None,
) -> AssertionOutcome:
    kind = assertion.type
    if kind == "contains":
        return _substring(assertion, answer, negate=False, casefold=False)
    if kind == "contains_ci":
        return _substring(assertion, answer, negate=False, casefold=True)
    if kind == "not_contains":
        return _substring(assertion, answer, negate=True, casefold=False)
    if kind == "equals":
        return _equals(assertion, answer, negate=False)
    if kind == "not_equals":
        return _equals(assertion, answer, negate=True)
    if kind == "regex":
        return _regex(assertion, answer)
    if kind == "json_schema":
        return _json_schema(assertion, answer)
    if kind == "similarity":
        return _similarity(assertion, answer)
    if kind == "python":
        return _python(assertion, answer, allow_python=allow_python, item=item)
    return _fail(f"unknown assertion type: {kind}")


def _substring(assertion: Assertion, answer: str, *, negate: bool, casefold: bool) -> AssertionOutcome:
    if assertion.value is None:
        return _missing(assertion.type, "value")
    expected = assertion.value
    haystack = answer.casefold() if casefold else answer
    needle = expected.casefold() if casefold else expected
    found = needle in haystack
    passed = (not found) if negate else found
    if negate:
        failure = f"expected not to contain {expected!r}"
        success = f"does not contain {expected!r}"
    elif casefold:
        failure = f"expected to contain {expected!r} (case-insensitive)"
        success = f"contains {expected!r} (case-insensitive)"
    else:
        failure = f"expected to contain {expected!r}"
        success = f"contains {expected!r}"
    return _binary(passed, success=success, failure=failure)


def _equals(assertion: Assertion, answer: str, *, negate: bool) -> AssertionOutcome:
    if assertion.value is None:
        return _missing(assertion.type, "value")
    same = answer.strip() == assertion.value.strip()
    passed = (not same) if negate else same
    if negate:
        return _binary(
            passed,
            success=f"does not equal {assertion.value!r}",
            failure=f"expected answer not to equal {assertion.value!r}",
        )
    return _binary(
        passed,
        success=f"equals {assertion.value!r}",
        failure=f"expected answer to equal {assertion.value!r}",
    )


def _regex(assertion: Assertion, answer: str) -> AssertionOutcome:
    if assertion.pattern is None:
        return _missing("regex", "pattern")
    try:
        pattern = re.compile(assertion.pattern, re.S)
    except re.error as exc:
        return _fail(f"invalid regex: {exc}")
    passed = pattern.search(answer) is not None
    return _binary(
        passed,
        success=f"matches {assertion.pattern!r}",
        failure=f"expected a match for {assertion.pattern!r}",
    )


def _json_schema(assertion: Assertion, answer: str) -> AssertionOutcome:
    if assertion.schema_ is None:
        return _missing("json_schema", "schema")
    try:
        instance = _parse_answer_json(answer)
    except ValueError:
        return _fail("answer is not JSON")
    try:
        validator = Draft202012Validator(assertion.schema_)
    except SchemaError as exc:
        return _fail(f"invalid json schema: {exc.message}")
    error = next(validator.iter_errors(instance), None)
    if error is not None:
        return _fail(error.message)
    return _binary(True, success="matches json schema", failure="")


def _similarity(assertion: Assertion, answer: str) -> AssertionOutcome:
    reference = assertion.value or ""
    try:
        score = similarity(assertion.metric, answer, reference)
    except UnsupportedMetricError as exc:
        return _fail(str(exc))
    threshold = _DEFAULT_SIMILARITY if assertion.threshold is None else assertion.threshold
    passed = score >= threshold
    relation = "meets" if passed else "below"
    return AssertionOutcome(
        passed=passed,
        score=score,
        detail=f"similarity {score:.4f} {relation} threshold {threshold:.4f}",
    )


def _python(
    assertion: Assertion,
    answer: str,
    *,
    allow_python: bool,
    item: dict[str, Any] | None,
) -> AssertionOutcome:
    if not allow_python:
        return AssertionOutcome(
            passed=False,
            score=0.0,
            detail="python assertion skipped: re-run with --allow-python",
            skipped=True,
        )
    try:
        raw = run_python_grader(assertion.source or "", {"output_text": answer}, item or {})
    except SandboxError as exc:
        return _fail(str(exc))
    score = _unit(float(raw))
    threshold = _DEFAULT_PYTHON if assertion.threshold is None else assertion.threshold
    passed = score >= threshold
    relation = "meets" if passed else "below"
    return AssertionOutcome(
        passed=passed,
        score=score,
        detail=f"python grader score {score:.4f} {relation} threshold {threshold:.4f}",
    )


def _parse_answer_json(answer: str) -> Any:
    text = answer.strip()
    fence = _FENCE_RE.search(text)
    if fence:
        parsed = _try_parse_json(fence.group(1).strip())
        if parsed[0]:
            return parsed[1]
    parsed = _try_parse_json(text)
    if parsed[0]:
        return parsed[1]
    raise ValueError("answer is not JSON")


def _try_parse_json(text: str) -> tuple[bool, Any]:
    if not text:
        return False, None
    try:
        return True, json.loads(text)
    except json.JSONDecodeError:
        pass
    block = _first_json_block(text)
    if block is None or block == text:
        return False, None
    try:
        return True, json.loads(block)
    except json.JSONDecodeError:
        return False, None


def _first_json_block(text: str) -> str | None:
    start = next((i for i, ch in enumerate(text) if ch in "{["), None)
    if start is None:
        return None
    stack: list[str] = []
    closing = {"{": "}", "[": "]"}
    in_string = False
    escape = False
    for index in range(start, len(text)):
        ch = text[index]
        if in_string:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch in closing:
            stack.append(closing[ch])
        elif ch in "}]":
            if not stack or stack[-1] != ch:
                return None
            stack.pop()
            if not stack:
                return text[start : index + 1]
    return None


def _missing(kind: str, field: str) -> AssertionOutcome:
    return _fail(f"{kind} assertion requires a {field}")


def _fail(detail: str) -> AssertionOutcome:
    return AssertionOutcome(passed=False, score=0.0, detail=detail)


def _binary(passed: bool, *, success: str, failure: str) -> AssertionOutcome:
    return AssertionOutcome(
        passed=passed, score=1.0 if passed else 0.0, detail=success if passed else failure
    )


def _unit(value: float) -> float:
    if value < 0.0:
        return 0.0
    if value > 1.0:
        return 1.0
    return value
