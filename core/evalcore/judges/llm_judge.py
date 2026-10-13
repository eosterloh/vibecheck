"""Shared machinery for LLM-backed judges: versioned prompts, k-sample averaging, caching, offline fallback."""

from __future__ import annotations

import hashlib
from abc import ABC, abstractmethod
from functools import lru_cache
from pathlib import Path
from typing import Any

from .. import llm
from ..cache import JudgeCache, cache_key
from ..models import Case, Response, Score

OFFLINE_VERSION = "heuristic-v1"


class JudgeError(Exception):
    pass


def prompts_root() -> Path:
    here = Path(__file__).resolve().parent.parent
    for candidate in (here / "judge_prompts", here.parent / "judge_prompts"):
        if candidate.is_dir():
            return candidate
    raise FileNotFoundError("judge_prompts directory not found")


@lru_cache(maxsize=64)
def load_prompt(version: str, name: str) -> tuple[str, str]:
    text = (prompts_root() / version / f"{name}.md").read_text()
    return text, hashlib.sha256(text.encode()).hexdigest()[:12]


def format_contexts(resp: Response, limit_chars: int = 12000) -> str:
    if not resp.contexts:
        return "(no context returned)"
    parts, used = [], 0
    for i, c in enumerate(resp.contexts, 1):
        label = f"[{i}]" + (f" ({c.id})" if c.id else "")
        chunk = f"{label} {c.text.strip()}"
        if used + len(chunk) > limit_chars:
            parts.append(f"[{i}] (truncated)")
            break
        parts.append(chunk)
        used += len(chunk)
    return "\n\n".join(parts)


class LLMJudge(ABC):
    """Base for faithfulness / correctness / refusal. Subclasses provide applicability, offline and LLM scoring."""

    name: str = ""
    version: str = "v1"
    prompt_name: str = ""

    def __init__(self, model: str, *, prompts: str = "v1", cache: JudgeCache | None = None) -> None:
        self.model = model
        self.version = prompts
        self.cache = cache
        if model == llm.OFFLINE:
            self.template, self.prompt_hash = "", OFFLINE_VERSION
        else:
            self.template, self.prompt_hash = load_prompt(prompts, self.prompt_name)

    @property
    def judge_label(self) -> str:
        return llm.OFFLINE if self.model == llm.OFFLINE else self.model

    @abstractmethod
    def applies(self, case: Case, resp: Response) -> bool: ...

    @abstractmethod
    def offline(self, case: Case, resp: Response) -> Score | None: ...

    @abstractmethod
    def prompt_vars(self, case: Case, resp: Response) -> dict[str, str]: ...

    @abstractmethod
    def parse(self, data: dict[str, Any], case: Case, resp: Response) -> tuple[float | None, str]:
        """Map one LLM JSON reply to (value in [0,1] or None if not applicable, reasoning)."""

    def _score(self, value: float, reasoning: str, *, samples: list[float] | None = None) -> Score:
        return Score(
            value=round(value, 6),
            samples=samples if samples is not None else [value],
            reasoning=reasoning,
            judge=self.judge_label,
            prompt_hash=self.prompt_hash,
            version=self.version if self.model != llm.OFFLINE else OFFLINE_VERSION,
        )

    async def score(self, case: Case, resp: Response, *, k: int = 2) -> Score | None:
        if not self.applies(case, resp):
            return None
        if resp.error:
            return self._score(0.0, f"target error: {resp.error}")
        if self.model == llm.OFFLINE:
            return self.offline(case, resp)

        key = cache_key(
            judge=self.name,
            version=self.version,
            prompt=self.prompt_hash,
            model=self.model,
            k=k,
            input=case.input,
            reference=case.reference,
            expect=case.expect,
            answer=resp.answer,
            contexts=[c.text for c in resp.contexts or []],
        )
        if self.cache and (hit := self.cache.get(key)):
            return hit

        content = self.template.format(**self.prompt_vars(case, resp))
        messages = [{"role": "user", "content": content}]
        samples: list[float] = []
        reasons: list[str] = []
        cost = 0.0
        for _ in range(max(1, k)):
            try:
                data, res = await llm.complete_json(self.model, messages, temperature=0.0)
            except llm.LLMError as e:
                raise JudgeError(f"{self.name}: {e}") from e
            cost += res.cost_usd
            value, why = self.parse(data, case, resp)
            if value is None:
                return None
            samples.append(value)
            reasons.append(why)
        mean = sum(samples) / len(samples)
        out = self._score(mean, reasons[0], samples=samples).model_copy(update={"cost_usd": cost})
        if self.cache:
            self.cache.put(key, out)
        return out
