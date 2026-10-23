"""Map an external-results/v1 document onto the stats gate.

The uploaded JSON is not a suite run. Per-case numbers become a ``RunResult`` so the
existing paired bootstrap, noise floor, and scorecard apply. ``latency`` and
``latency_ms`` use the latency rule (milliseconds). Other metrics use
``gate.directions``. The decider is forced to ``stats``: jev is not called, so it
cannot outrank the stats verdict. Hard-fail predicates are applied after that
verdict and are not cleared.
"""

from __future__ import annotations

import hashlib
import json
import math
import operator
import re
from collections.abc import Callable
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from evalcore.models import CaseResult, GateConfig, GateResult, MetricVerdict, Response, RunResult, Score
from evalcore.stats.gate import worst_verdict

from .tokens import REPO_RE

SCHEMA_ID = "external-results/v1"
BASELINE_WINDOW = 3
MAX_CASES = 2000
MAX_METRICS = 32
LATENCY_NAMES = frozenset({"latency", "latency_ms"})
SCHEMA_PATH = Path(__file__).resolve().parents[2] / "schemas" / "external-results-v1.schema.json"
EXAMPLE_PATH = Path(__file__).resolve().parents[2] / "host" / "examples" / "familiar-results.v1.json"

_METRIC_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
_SUITE_RE = re.compile(r"^[a-z][a-z0-9_-]{0,63}$")
_SHA_RE = re.compile(r"^[0-9a-fA-F]{7,64}$")
_OPS: dict[str, Callable[[float, float], bool]] = {
    ">": operator.gt,
    ">=": operator.ge,
    "<": operator.lt,
    "<=": operator.le,
    "==": operator.eq,
    "!=": operator.ne,
}
Direction = Literal["higher", "lower"]
Role = Literal["pr", "baseline"]


class _Doc(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class HardFail(_Doc):
    op: Literal[">", ">=", "<", "<=", "==", "!="]
    threshold: float

    @field_validator("threshold")
    @classmethod
    def _finite(cls, value: float) -> float:
        if not math.isfinite(value):
            raise ValueError("must be a finite number")
        return float(value)


class MetricSpec(_Doc):
    name: str
    value: float
    direction: Direction
    gated: bool = True
    unit: str | None = None
    hard_fail: HardFail | None = None

    @field_validator("value")
    @classmethod
    def _finite(cls, value: float) -> float:
        if not math.isfinite(value):
            raise ValueError("must be a finite number")
        return float(value)

    @field_validator("unit")
    @classmethod
    def _unit(cls, value: str | None) -> str | None:
        if value is not None and (not value or len(value) > 32 or any(ch.isspace() for ch in value)):
            raise ValueError("unit must be 1-32 characters without spaces")
        return value


class CaseSpec(_Doc):
    id: str
    metrics: dict[str, float]

    @field_validator("id")
    @classmethod
    def _id(cls, value: str) -> str:
        if not value or len(value) > 200 or any(ch.isspace() for ch in value):
            raise ValueError("must be 1-200 characters without spaces")
        return value

    @field_validator("metrics")
    @classmethod
    def _metrics(cls, value: dict[str, float]) -> dict[str, float]:
        for name, number in value.items():
            if (
                isinstance(number, bool)
                or not isinstance(number, int | float)
                or not math.isfinite(float(number))
            ):
                raise ValueError(f"{name} must be a finite number")
        return value


class ExternalResults(_Doc):
    schema_version: Literal["external-results/v1"] = Field(alias="schema")
    repo: str
    sha: str
    run_id: str
    metrics: list[MetricSpec] = Field(min_length=1, max_length=MAX_METRICS)
    pr: int | None = Field(default=None, ge=1)
    base_ref: str = "main"
    ref: str | None = None
    suite: str = "external"
    suite_version: str = ""
    role: Role | None = None
    min_effect: float = Field(default=0.03, gt=0, le=1)
    cases: list[CaseSpec] = Field(default_factory=list, max_length=MAX_CASES)

    @field_validator("run_id")
    @classmethod
    def _run_id(cls, value: str) -> str:
        if not value or len(value) > 200 or any(ch.isspace() for ch in value):
            raise ValueError("must be 1-200 characters without spaces")
        return value

    @field_validator("suite_version")
    @classmethod
    def _suite_version(cls, value: str) -> str:
        if len(value) > 64 or any(ch.isspace() for ch in value):
            raise ValueError("must be at most 64 characters without spaces")
        return value

    @field_validator("ref")
    @classmethod
    def _ref(cls, value: str | None) -> str | None:
        if value is not None and (not value or len(value) > 300 or any(ch.isspace() for ch in value)):
            raise ValueError("must be 1-300 characters without spaces")
        return value

    @model_validator(mode="after")
    def _cross(self) -> ExternalResults:
        if not REPO_RE.fullmatch(self.repo):
            raise ValueError("repo must be owner/name")
        if not _SHA_RE.fullmatch(self.sha):
            raise ValueError("sha must be a 7-64 character hex git sha")
        if not self.base_ref or len(self.base_ref) > 200 or any(ch.isspace() for ch in self.base_ref):
            raise ValueError("base_ref must be a branch name")
        if not _SUITE_RE.fullmatch(self.suite):
            raise ValueError("suite must be a short lowercase name")
        names = [metric.name for metric in self.metrics]
        if any(not _METRIC_RE.fullmatch(name) for name in names):
            raise ValueError("metric names must match ^[a-z][a-z0-9_]{0,63}$")
        if len(names) != len(set(names)):
            raise ValueError("duplicate metric names")
        gate_names = [gate_metric_name(name) for name in names]
        if len(gate_names) != len(set(gate_names)):
            raise ValueError("latency and latency_ms are the same metric")
        for metric in self.metrics:
            if metric.name in LATENCY_NAMES and metric.direction != "lower":
                raise ValueError(f"{metric.name} is milliseconds and must be direction lower")
        role: Role = self.role or ("pr" if self.pr is not None else "baseline")
        if role == "pr" and self.pr is None:
            raise ValueError("pr is required when role is pr")
        if role == "baseline" and self.pr is not None:
            raise ValueError("omit pr on a baseline run")
        self.role = role
        declared = set(names)
        problems: list[str] = []
        seen: set[str] = set()
        for case in self.cases:
            if case.id in seen:
                problems.append(f"duplicate case id {case.id}")
            seen.add(case.id)
            missing = [name for name in names if name not in case.metrics]
            extra = [name for name in case.metrics if name not in declared]
            if missing:
                problems.append(f"{case.id} missing {', '.join(missing)}")
            if extra:
                problems.append(f"{case.id} undeclared {', '.join(extra)}")
        if problems:
            raise ValueError("case metrics must match the metrics array: " + "; ".join(problems[:8]))
        return self


def format_validation(exc: ValidationError) -> str:
    parts: list[str] = []
    for err in exc.errors():
        loc = ".".join(str(item) for item in err["loc"])
        message = str(err["msg"])
        parts.append(f"{loc}: {message}" if loc else message)
    return "; ".join(parts)


def parse_results(payload: object) -> ExternalResults:
    if not isinstance(payload, dict):
        raise ValueError("expected a JSON object")
    try:
        return ExternalResults.model_validate(payload)
    except ValidationError as exc:
        raise ValueError(format_validation(exc)) from exc


def resolved_role(doc: ExternalResults) -> Role:
    if doc.role is None:
        raise RuntimeError("role was not resolved")
    return doc.role


def gate_metric_name(name: str) -> str:
    if name in LATENCY_NAMES:
        return "latency"
    return name


def window_ref(doc: ExternalResults) -> str:
    """Branch the baseline window is stored under. A push ref wins for baseline runs."""
    if resolved_role(doc) == "baseline" and doc.ref and doc.ref.startswith("refs/heads/"):
        branch = doc.ref.removeprefix("refs/heads/")
        if branch:
            return branch
    return doc.base_ref


def metric_names(doc: ExternalResults) -> list[str]:
    names: list[str] = []
    for metric in doc.metrics:
        gname = gate_metric_name(metric.name)
        if gname not in names:
            names.append(gname)
    return names


def contract_hash(doc: ExternalResults) -> str:
    """Identity of the metric contract. Values and case rows are not part of it."""
    metrics = []
    for metric in sorted(doc.metrics, key=lambda item: item.name):
        rule = None
        if metric.hard_fail is not None:
            rule = {"op": metric.hard_fail.op, "threshold": metric.hard_fail.threshold}
        metrics.append(
            {
                "name": gate_metric_name(metric.name),
                "source": metric.name,
                "direction": metric.direction,
                "gated": metric.gated,
                "hard_fail": rule,
            }
        )
    payload = {
        "schema": SCHEMA_ID,
        "suite": doc.suite,
        "suite_version": doc.suite_version,
        "min_effect": doc.min_effect,
        "metrics": metrics,
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def gate_config(doc: ExternalResults) -> GateConfig:
    gated: list[str] = []
    directions: dict[str, Direction] = {}
    for metric in doc.metrics:
        gname = gate_metric_name(metric.name)
        if metric.gated and gname not in gated:
            gated.append(gname)
        if gname != "latency":
            directions[gname] = metric.direction
    return GateConfig(
        min_effect=doc.min_effect,
        gated=gated,
        directions=directions,
        decider="stats",
        baseline_runs=BASELINE_WINDOW,
    )


def to_run(doc: ExternalResults) -> RunResult:
    cases: list[CaseResult] = []
    rows = doc.cases
    synthetic = False
    if not rows:
        synthetic = True
        rows = [CaseSpec(id="aggregate", metrics={metric.name: metric.value for metric in doc.metrics})]
    for case in rows:
        scores: dict[str, Score] = {}
        latency = 0.0
        for name, value in case.metrics.items():
            if name in LATENCY_NAMES:
                latency = float(value)
                continue
            scores[name] = Score(
                value=float(value),
                samples=[float(value)],
                judge="external",
                reasoning="",
                version=SCHEMA_ID,
            )
        cases.append(
            CaseResult(
                case_id=case.id,
                origin="external",
                response=Response(latency_ms=latency),
                scores=scores,
            )
        )
    return RunResult(
        run_id=doc.run_id,
        suite_name=doc.suite,
        suite_hash=contract_hash(doc),
        target="external",
        label="aggregate" if synthetic else resolved_role(doc),
        judge_model="external",
        cases=cases,
    )


def no_baseline_gate(doc: ExternalResults, ref: str) -> GateResult:
    note = (
        f"No baseline runs on {ref} for suite {doc.suite}. "
        "Push a results file on that branch before gating a pull request. "
        "This is an infra error, not a pass."
    )
    return GateResult(
        verdict="warn",
        decider="stats",
        stats_verdict="warn",
        reasoning=note,
        metrics=[],
        base_runs=0,
        pr_runs=1,
        suite_name=doc.suite,
        notes=[note],
        infra=True,
    )


def annotate_directions(gate: GateResult, doc: ExternalResults) -> GateResult:
    names = [
        metric.name
        for metric in doc.metrics
        if metric.direction == "lower" and gate_metric_name(metric.name) != "latency"
    ]
    if not names:
        return gate
    note = (
        "Lower-better metrics ("
        + ", ".join(names)
        + ") fail when they increase past the threshold. The table shows the raw values."
    )
    return gate.model_copy(update={"notes": [*gate.notes, note]})


def _trips(value: float, rule: HardFail) -> bool:
    return _OPS[rule.op](value, rule.threshold)


def _hard_fail_hit(metric: MetricSpec, run: RunResult) -> float | None:
    rule = metric.hard_fail
    if rule is None:
        return None
    if _trips(metric.value, rule):
        return metric.value
    if gate_metric_name(metric.name) == "latency":
        for case in run.cases:
            if _trips(case.response.latency_ms, rule):
                return case.response.latency_ms
        return None
    for case in run.cases:
        score = case.scores.get(metric.name)
        if score is not None and _trips(score.value, rule):
            return score.value
    return None


def apply_hard_fails(gate: GateResult, doc: ExternalResults, run: RunResult) -> GateResult:
    """Force a fail when a predicate trips. This runs after stats (and after jev, if any)."""
    updated: list[MetricVerdict] = list(gate.metrics)
    index = {item.metric: i for i, item in enumerate(updated)}
    notes = list(gate.notes)
    tripped = False
    for metric in doc.metrics:
        if metric.hard_fail is None:
            continue
        hit = _hard_fail_hit(metric, run)
        if hit is None:
            continue
        tripped = True
        gname = gate_metric_name(metric.name)
        reason = (
            f"hard fail: {metric.name} {metric.hard_fail.op} {metric.hard_fail.threshold:g} "
            f"(got {hit:g}). jev cannot clear a hard fail."
        )
        notes.append(reason)
        current = index.get(gname)
        if current is None:
            updated.append(
                MetricVerdict(
                    metric=gname,
                    gated=True,
                    verdict="fail",
                    base_mean=0.0,
                    pr_mean=hit,
                    delta=hit,
                    ci_low=hit,
                    ci_high=hit,
                    noise_floor=0.0,
                    threshold=metric.hard_fail.threshold,
                    n_cases=0,
                    reasoning=reason,
                )
            )
            index[gname] = len(updated) - 1
            continue
        previous = updated[current]
        updated[current] = previous.model_copy(
            update={
                "verdict": "fail",
                "gated": True,
                "improved": False,
                "borderline": False,
                "reasoning": f"{reason} Stats: {previous.reasoning}",
            }
        )
    if not tripped:
        return gate
    overall = worst_verdict(item.verdict for item in updated)
    return gate.model_copy(
        update={
            "verdict": overall,
            "reasoning": notes[-1],
            "metrics": updated,
            "notes": notes,
            "borderline": False,
        }
    )
