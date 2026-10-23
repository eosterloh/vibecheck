"""Typed data model shared by every stage: suite → run → gate."""

from __future__ import annotations

import statistics
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

DEFAULT_METRICS = ["faithfulness", "correctness", "refusal", "context_recall", "latency"]
SCORE_METRICS = {"faithfulness", "correctness", "refusal", "context_recall", "assertions"}
Verdict = Literal["pass", "warn", "fail"]


class _Model(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="forbid")


# ---------------------------------------------------------------- suite


class Message(_Model):
    role: Literal["system", "developer", "user", "assistant"] = "user"
    content: str


class Assertion(_Model):
    """Deterministic, no-LLM check on the answer."""

    type: Literal[
        "contains",
        "contains_ci",
        "not_contains",
        "equals",
        "not_equals",
        "regex",
        "json_schema",
        "similarity",
        "python",
    ]
    value: str | None = None
    pattern: str | None = None
    schema_: dict[str, Any] | None = Field(default=None, alias="schema")
    metric: Literal["fuzzy_match", "bleu", "rouge_l", "cosine"] = "fuzzy_match"
    threshold: float | None = None
    source: str | None = None
    name: str | None = None


class HttpTarget(_Model):
    kind: Literal["http"] = "http"
    url: str
    method: str = "POST"
    headers: dict[str, str] = Field(default_factory=dict)
    body_template: str = '{"question": "{{input}}"}'
    answer_path: str = "$.answer"
    contexts_path: str | None = None
    doc_ids_path: str | None = None
    stream: bool = False
    concurrency: int = 4
    timeout_s: float = 60.0
    retries: int = 2
    # Names that may be interpolated from the environment into the URL and headers.
    # Empty means any non-credential variable. Credential names still need EVALBOT_ALLOWED_ENV.
    allowed_env: list[str] = Field(default_factory=list)
    # Hosts this target may call. Empty means no suite-level pin.
    # EVALBOT_ALLOWED_HOSTS, when set, is a ceiling the suite cannot widen.
    allowed_hosts: list[str] = Field(default_factory=list)


class ModelPromptTarget(_Model):
    """Call a model with a message template (prompt-only evals, e.g. imported from OpenAI)."""

    kind: Literal["model_prompt"] = "model_prompt"
    model: str
    input_messages: list[Message]
    temperature: float | None = None
    max_tokens: int | None = None
    top_p: float | None = None
    seed: int | None = None
    replay: Literal["never", "fallback", "always"] = "fallback"
    concurrency: int = 4
    timeout_s: float = 60.0
    retries: int = 2


Target = Annotated[HttpTarget | ModelPromptTarget, Field(discriminator="kind")]


class GateConfig(_Model):
    min_effect: float = 0.03
    gated: list[str] = Field(default_factory=lambda: ["faithfulness", "correctness", "refusal"])
    baseline_runs: int = 3
    bootstrap: int = 2000
    alpha: float = 0.05
    latency_pct: float = 0.20
    latency_ms: float = 200.0
    # auto: stats, unless EVALBOT_JEV=1. jev: call the model. stats: never call it.
    # OPENROUTER_API_KEY alone does not select jev (that key is also used for judges).
    decider: Literal["auto", "stats", "jev"] = "auto"
    jev_model: str = "typesafe/jev-router"
    # Confidence jev must report to overturn a significant, non-borderline stats fail.
    jev_override_confidence: float = 0.9
    # higher: a drop is a regression. lower: an increase is a regression.
    # The latency metric ignores this and keeps the p95 rule.
    directions: dict[str, Literal["higher", "lower"]] = Field(default_factory=dict)


class JudgeConfig(_Model):
    model: str = "default"
    samples: int = 2
    prompts: str = "v1"
    concurrency: int = 8


class GraderSpec(_Model):
    """Custom metric carried over from another eval tool (e.g. an OpenAI grader)."""

    name: str
    type: Literal["label_model", "score_model", "multi"]
    model: str = "default"
    input: list[Message] = Field(default_factory=list)
    labels: list[str] = Field(default_factory=list)
    passing_labels: list[str] = Field(default_factory=list)
    range: tuple[float, float] = (0.0, 1.0)
    pass_threshold: float | None = None
    inputs: list[str] = Field(default_factory=list)
    calculate_output: str | None = None


class Case(_Model):
    id: str
    input: str
    reference: str | None = None
    sources: list[str] = Field(default_factory=list)
    expect: Literal["answer", "refuse"] = "answer"
    assert_: list[Assertion] = Field(default_factory=list, alias="assert")
    origin: str = "manual"
    vars: dict[str, Any] = Field(default_factory=dict)
    tags: list[str] = Field(default_factory=list)
    meta: dict[str, Any] = Field(default_factory=dict)


class Suite(_Model):
    version: int = 1
    name: str
    target: Target
    metrics: list[str] = Field(default_factory=lambda: list(DEFAULT_METRICS))
    gate: GateConfig = Field(default_factory=GateConfig)
    judge: JudgeConfig = Field(default_factory=JudgeConfig)
    graders: list[GraderSpec] = Field(default_factory=list)
    cases: list[Case]
    meta: dict[str, Any] = Field(default_factory=dict)
    x_openai: dict[str, Any] | None = Field(default=None, alias="x-openai")

    @model_validator(mode="after")
    def _check(self) -> Suite:
        ids = [c.id for c in self.cases]
        dupes = sorted({i for i in ids if ids.count(i) > 1})
        if dupes:
            raise ValueError(f"duplicate case ids: {', '.join(dupes)}")
        known = SCORE_METRICS | {"latency"} | {g.name for g in self.graders}
        unknown = [m for m in self.metrics if m not in known]
        if unknown:
            raise ValueError(f"unknown metrics: {', '.join(unknown)} (known: {', '.join(sorted(known))})")
        return self

    def effective_metrics(self) -> list[str]:
        metrics = list(self.metrics)
        if "assertions" not in metrics and any(c.assert_ for c in self.cases):
            metrics.append("assertions")
        return metrics


# ---------------------------------------------------------------- run


class Context(_Model):
    text: str
    id: str | None = None


class Response(_Model):
    answer: str = ""
    contexts: list[Context] | None = None
    latency_ms: float = 0.0
    ttfb_ms: float | None = None
    raw: Any = None
    error: str | None = None
    status_code: int | None = None
    attempts: int = 1
    replayed: bool = False


class Score(_Model):
    value: float
    samples: list[float] = Field(default_factory=list)
    reasoning: str = ""
    judge: str = "deterministic"
    prompt_hash: str | None = None
    version: str = "v1"
    cost_usd: float = 0.0
    cached: bool = False

    @property
    def sample_sd(self) -> float:
        return statistics.stdev(self.samples) if len(self.samples) > 1 else 0.0


class CaseResult(_Model):
    case_id: str
    origin: str = "manual"
    expect: Literal["answer", "refuse"] = "answer"
    response: Response
    scores: dict[str, Score] = Field(default_factory=dict)
    judge_errors: dict[str, str] = Field(default_factory=dict)


class RunResult(_Model):
    run_id: str
    suite_name: str
    suite_hash: str
    target: str
    label: str = "run"
    started_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    wall_time_s: float = 0.0
    judge_model: str = "offline"
    cost_usd: float = 0.0
    cases: list[CaseResult]

    def values(self, metric: str) -> dict[str, float]:
        if metric == "latency":
            return {c.case_id: c.response.latency_ms for c in self.cases if c.response.error is None}
        return {c.case_id: c.scores[metric].value for c in self.cases if metric in c.scores}

    def sample_sds(self, metric: str) -> dict[str, float]:
        return {c.case_id: c.scores[metric].sample_sd for c in self.cases if metric in c.scores}

    def summary(self, metrics: list[str]) -> dict[str, float | None]:
        out: dict[str, float | None] = {}
        for m in metrics:
            vals = list(self.values(m).values())
            if m == "latency":
                out["latency_p50_ms"] = _pct(vals, 50)
                out["latency_p95_ms"] = _pct(vals, 95)
            else:
                out[m] = sum(vals) / len(vals) if vals else None
        out["errors"] = float(sum(1 for c in self.cases if c.response.error))
        return out


def _pct(vals: list[float], q: float) -> float | None:
    if not vals:
        return None
    import numpy as np

    return float(np.percentile(vals, q))


class NoiseStats(_Model):
    run_means: list[float]
    run_sd: float
    judge_sd: float
    sigma: float
    floor: float


class Baseline(_Model):
    suite_name: str
    suite_hash: str
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    runs: list[RunResult]
    noise: dict[str, NoiseStats] = Field(default_factory=dict)


# ---------------------------------------------------------------- gate


class CaseDelta(_Model):
    case_id: str
    base: float
    pr: float
    delta: float


class MetricVerdict(_Model):
    metric: str
    gated: bool
    verdict: Verdict
    improved: bool = False
    base_mean: float
    pr_mean: float
    delta: float
    ci_low: float
    ci_high: float
    noise_floor: float
    threshold: float
    n_cases: int
    confidence: float | None = None
    reasoning: str = ""
    borderline: bool = False
    cited_cases: list[CaseDelta] = Field(default_factory=list)
    extra: dict[str, float] = Field(default_factory=dict)


class GateResult(_Model):
    verdict: Verdict
    decider: Literal["stats", "jev"] = "stats"
    stats_verdict: Verdict
    confidence: float | None = None
    reasoning: str = ""
    borderline: bool = False
    metrics: list[MetricVerdict]
    base_runs: int
    pr_runs: int
    suite_name: str
    notes: list[str] = Field(default_factory=list)
    cost_usd: float = 0.0
    # Missing or incomparable data. Exit 3 even when the verdict is warn or fail.
    infra: bool = False

    def exit_code(self, fail_on: Literal["warn", "fail"] = "fail") -> int:
        if self.infra:
            return 3
        if self.verdict == "fail":
            return 1
        if self.verdict == "warn" and fail_on == "warn":
            return 2
        return 0
