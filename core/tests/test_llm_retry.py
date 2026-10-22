"""A 429 from the judge provider is retried. Auth failures are not."""

from __future__ import annotations

import sys
import types

import pytest

from evalcore import llm


async def test_rate_limit_is_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = {"n": 0}

    async def acompletion(**_kwargs: object) -> object:
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("429 rate limit")

        message = types.SimpleNamespace(content='{"ok": true}')
        choice = types.SimpleNamespace(message=message)
        return types.SimpleNamespace(choices=[choice])

    fake = types.ModuleType("litellm")
    fake.acompletion = acompletion  # type: ignore[attr-defined]
    fake.completion_cost = lambda **_kwargs: 0.0  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "litellm", fake)
    monkeypatch.setattr(llm, "has_credentials", lambda _model: True)

    async def _no_sleep(_seconds: float) -> None:
        return None

    monkeypatch.setattr(llm.asyncio, "sleep", _no_sleep)
    result = await llm.complete("openai/gpt-4.1-mini", [{"role": "user", "content": "ping"}], retries=2)
    assert result.text == '{"ok": true}'
    assert calls["n"] == 2


async def test_auth_failure_is_not_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = {"n": 0}

    async def acompletion(**_kwargs: object) -> object:
        calls["n"] += 1
        raise RuntimeError("invalid api key")

    fake = types.ModuleType("litellm")
    fake.acompletion = acompletion  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "litellm", fake)
    monkeypatch.setattr(llm, "has_credentials", lambda _model: True)
    with pytest.raises(llm.LLMUnavailableError):
        await llm.complete("openai/gpt-4.1-mini", [{"role": "user", "content": "ping"}], retries=2)
    assert calls["n"] == 1
