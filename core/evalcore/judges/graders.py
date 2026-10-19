"""Custom graders carried over from other eval tools: label_model, score_model and multi (composite)."""

from __future__ import annotations

import json
import re
from typing import Any

from jinja2 import ChainableUndefined
from jinja2.sandbox import SandboxedEnvironment

from .. import llm
from ..cache import JudgeCache, cache_key
from ..models import Case, GraderSpec, Response, Score
from .llm_judge import JudgeError, load_prompt

_env = SandboxedEnvironment(undefined=ChainableUndefined, autoescape=False)


def ident(name: str) -> str:
    """Formula-safe identifier for a grader name (`overall.accuracy` -> `overall__accuracy`)."""
    out = re.sub(r"[^0-9A-Za-z_]", "__", name)
    return f"_{out}" if out[:1].isdigit() else out


def _sample(resp: Response) -> dict[str, Any]:
    sample: dict[str, Any] = {"output_text": resp.answer}
    try:
        sample["output_json"] = json.loads(resp.answer)
    except (json.JSONDecodeError, TypeError):
        sample["output_json"] = {}
    return sample


def _recorded(case: Case, name: str) -> dict[str, Any] | None:
    rec = (case.meta.get("x-openai") or {}).get("recorded_results") or {}
    hit = rec.get(name)
    return hit if isinstance(hit, dict) else None


class GraderJudge:
    """LLM judge whose rubric was copied verbatim from the source eval."""

    version = "v1"

    def __init__(
        self, spec: GraderSpec, model: str, *, prompts: str = "v1", cache: JudgeCache | None = None
    ) -> None:
        if spec.type == "multi":
            raise ValueError("multi graders are computed from their inputs, not judged")
        self.spec = spec
        self.name = spec.name
        self.model = model
        self.cache = cache
        self.suffix, self.prompt_hash = load_prompt(prompts, "grader_suffix")

    def _normalise(self, raw: float) -> float:
        lo, hi = self.spec.range
        if hi == lo:
            return 1.0 if raw >= hi else 0.0
        return min(1.0, max(0.0, (raw - lo) / (hi - lo)))

    def _replay(self, case: Case) -> Score | None:
        rec = _recorded(case, self.name)
        if rec is None:
            return None
        if self.spec.type == "label_model":
            value = 1.0 if rec.get("passed") else 0.0
        else:
            value = self._normalise(float(rec.get("score") or 0.0))
        return Score(
            value=value, samples=[value], reasoning="recorded grader result (replayed output)", judge="replay"
        )

    def _messages(self, case: Case, resp: Response) -> list[dict[str, str]]:
        ctx = {"item": case.vars, "sample": _sample(resp), "input": case.input}
        msgs = [
            {
                "role": m.role if m.role != "developer" else "system",
                "content": _env.from_string(m.content).render(**ctx),
            }
            for m in self.spec.input
        ]
        if self.spec.type == "label_model":
            fmt = f'Return {{"label": one of {json.dumps(self.spec.labels)}, "reasoning": "..."}}.'
        else:
            lo, hi = self.spec.range
            fmt = f'Return {{"score": a number from {lo} to {hi}, "reasoning": "..."}}.'
        msgs.append({"role": "user", "content": self.suffix.format(format_instructions=fmt)})
        return msgs

    async def score(self, case: Case, resp: Response, *, k: int = 2) -> Score | None:
        if resp.error:
            return Score(value=0.0, samples=[0.0], reasoning=f"target error: {resp.error}", judge=self.model)
        if resp.replayed and (replayed := self._replay(case)):
            return replayed
        if self.model == llm.OFFLINE:
            raise JudgeError(
                f"grader '{self.name}' needs an LLM judge (no API key found) or recorded outputs to replay"
            )
        messages = self._messages(case, resp)
        key = cache_key(
            judge=self.name, spec=self.spec.model_dump(mode="json"), model=self.model, k=k, messages=messages
        )
        if self.cache and (hit := self.cache.get(key)):
            return hit
        samples: list[float] = []
        why = ""
        cost = 0.0
        for _ in range(max(1, k)):
            try:
                data, res = await llm.complete_json(self.model, messages, temperature=0.0)
            except llm.LLMError as e:
                raise JudgeError(f"{self.name}: {e}") from e
            cost += res.cost_usd
            why = why or str(data.get("reasoning", ""))
            if self.spec.type == "label_model":
                label = str(data.get("label", "")).strip()
                samples.append(1.0 if label in self.spec.passing_labels else 0.0)
                why = why or f"label {label!r}"
            else:
                try:
                    raw = float(data.get("score", self.spec.range[0]))
                except (TypeError, ValueError):
                    raw = self.spec.range[0]
                samples.append(self._normalise(raw))
        mean = sum(samples) / len(samples)
        if self.spec.pass_threshold is not None and self.spec.type == "score_model":
            why = f"(threshold {self.spec.pass_threshold}) {why}"
        out = Score(
            value=mean,
            samples=samples,
            reasoning=why,
            judge=self.model,
            prompt_hash=self.prompt_hash,
            cost_usd=cost,
        )
        if self.cache:
            self.cache.put(key, out)
        return out


def compute_multi(spec: GraderSpec, values: dict[str, float]) -> Score | None:
    """Evaluate a composite grader formula over already-computed sub-scores (keys: identifiers)."""
    from ..importers.formula import evaluate

    if not spec.calculate_output:
        return None
    needed = [ident(n) for n in spec.inputs] if spec.inputs else []
    available = {ident(k): v for k, v in values.items()}
    missing = [n for n in needed if n not in available]
    if missing:
        return None
    try:
        raw = float(evaluate(spec.calculate_output, available))
    except Exception as e:
        raise JudgeError(f"multi grader '{spec.name}': {e}") from e
    lo, hi = spec.range
    value = raw if (lo, hi) == (0.0, 1.0) else (raw - lo) / (hi - lo) if hi != lo else raw
    value = min(1.0, max(0.0, value))
    return Score(value=value, samples=[value], reasoning=f"{spec.calculate_output} = {raw:.3f}")
