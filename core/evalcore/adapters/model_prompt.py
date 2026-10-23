"""Prompt-only adapter: render a message template and call ``evalcore.llm``."""

from __future__ import annotations

import asyncio
import time
from types import TracebackType
from typing import Any, Self

from jinja2 import ChainableUndefined
from jinja2.sandbox import SandboxedEnvironment

from evalcore import llm

from ..models import Case, ModelPromptTarget, Response

_JINJA = SandboxedEnvironment(undefined=ChainableUndefined, autoescape=False)


def _elapsed_ms(start: float) -> float:
    return (time.perf_counter() - start) * 1000.0


def _recorded_output(case: Case) -> str | None:
    block = case.meta.get("x-openai")
    if not isinstance(block, dict):
        return None
    output = block.get("recorded_output")
    if isinstance(output, str):
        return output
    return None


class ModelPromptAdapter:
    """Render ``input_messages`` and complete them, or replay a recorded output."""

    def __init__(self, target: ModelPromptTarget) -> None:
        self.target = target
        self._semaphore = asyncio.Semaphore(target.concurrency)

    def _messages(self, case: Case) -> list[dict[str, str]]:
        variables = {"item": case.vars, "input": case.input, "case": case.model_dump()}
        rendered: list[dict[str, str]] = []
        for message in self.target.input_messages:
            content = _JINJA.from_string(message.content).render(**variables)
            rendered.append({"role": message.role, "content": content})
        return rendered

    def _replay(self, recorded: str) -> Response:
        return Response(answer=recorded, raw=recorded, replayed=True, latency_ms=0.0)

    def _replay_or_missing(self, recorded: str | None) -> Response:
        if recorded is None:
            model = self.target.model
            return Response(error=f"no credentials for model {model} and no recorded output")
        return self._replay(recorded)

    async def call(self, case: Case) -> Response:
        async with self._semaphore:
            return await self._call(case)

    async def _call(self, case: Case) -> Response:
        recorded = _recorded_output(case)
        if self.target.replay == "always":
            if recorded is None:
                return Response(error="no recorded output to replay")
            return self._replay(recorded)
        if self.target.replay == "fallback" and not llm.has_credentials(self.target.model):
            return self._replay_or_missing(recorded)

        extra: dict[str, Any] = {}
        if self.target.top_p is not None:
            extra["top_p"] = self.target.top_p
        if self.target.seed is not None:
            extra["seed"] = self.target.seed
        start = time.perf_counter()
        try:
            messages = self._messages(case)
            result = await llm.complete(
                self.target.model,
                messages,
                temperature=self.target.temperature,
                max_tokens=self.target.max_tokens,
                timeout=self.target.timeout_s,
                retries=self.target.retries,
                extra=extra or None,
            )
        except llm.LLMUnavailableError as exc:
            if self.target.replay == "fallback":
                return self._replay_or_missing(recorded)
            return Response(error=str(exc), latency_ms=_elapsed_ms(start))
        except Exception as exc:
            return Response(error=str(exc) or exc.__class__.__name__, latency_ms=_elapsed_ms(start))
        return Response(
            answer=result.text,
            contexts=None,
            raw=result.text,
            latency_ms=_elapsed_ms(start),
        )

    async def aclose(self) -> None:
        return None

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self.aclose()

    def describe(self) -> str:
        return f"model_prompt {self.target.model}"
