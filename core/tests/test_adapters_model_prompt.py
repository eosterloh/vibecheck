from __future__ import annotations

from typing import Any

import pytest

from evalcore import llm
from evalcore.adapters import ModelPromptAdapter, make_adapter
from evalcore.llm import LLMResult, LLMUnavailableError
from evalcore.models import Case, Message, ModelPromptTarget


def _target(**overrides: Any) -> ModelPromptTarget:
    messages = overrides.pop(
        "input_messages",
        [Message(role="user", content="{{ input }}")],
    )
    data: dict[str, Any] = {
        "model": "openai/gpt-test",
        "input_messages": messages,
        "replay": "never",
    }
    data.update(overrides)
    return ModelPromptTarget(**data)


def _case(output: str | None = None, **overrides: Any) -> Case:
    meta: dict[str, Any] = {}
    if output is not None:
        meta["x-openai"] = {"recorded_output": output}
    data: dict[str, Any] = {"id": "c1", "input": "hi", "meta": meta}
    data.update(overrides)
    return Case(**data)


class _Complete:
    def __init__(self, text: str = "generated", exc: Exception | None = None) -> None:
        self.text = text
        self.exc = exc
        self.calls: list[tuple[Any, ...]] = []

    async def __call__(self, model: str, messages: list[dict[str, str]], **kwargs: Any) -> LLMResult:
        self.calls.append((model, messages, kwargs))
        if self.exc is not None:
            raise self.exc
        return LLMResult(text=self.text, model=model)


def _patch(
    monkeypatch: pytest.MonkeyPatch,
    *,
    credentials: bool = True,
    text: str = "generated",
    exc: Exception | None = None,
) -> _Complete:
    complete = _Complete(text=text, exc=exc)
    monkeypatch.setattr(llm, "complete", complete)
    monkeypatch.setattr(llm, "has_credentials", lambda _model: credentials)
    return complete


async def test_replay_always(monkeypatch: pytest.MonkeyPatch) -> None:
    complete = _patch(monkeypatch, credentials=True)
    adapter = ModelPromptAdapter(_target(replay="always"))
    resp = await adapter.call(_case("taped"))
    assert resp.answer == "taped"
    assert resp.replayed is True
    assert resp.latency_ms == 0.0
    assert resp.error is None
    assert complete.calls == []


async def test_replay_always_missing() -> None:
    adapter = ModelPromptAdapter(_target(replay="always"))
    resp = await adapter.call(_case())
    assert resp.error == "no recorded output to replay"
    assert resp.replayed is False


async def test_fallback_without_credentials_uses_recording(monkeypatch: pytest.MonkeyPatch) -> None:
    complete = _patch(monkeypatch, credentials=False)
    adapter = ModelPromptAdapter(_target(replay="fallback"))
    resp = await adapter.call(_case("taped"))
    assert resp.answer == "taped"
    assert resp.replayed is True
    assert resp.latency_ms == 0.0
    assert complete.calls == []


async def test_fallback_without_credentials_or_recording(monkeypatch: pytest.MonkeyPatch) -> None:
    complete = _patch(monkeypatch, credentials=False)
    model = "openai/gpt-test"
    adapter = ModelPromptAdapter(_target(model=model, replay="fallback"))
    resp = await adapter.call(_case())
    assert resp.error == f"no credentials for model {model} and no recorded output"
    assert resp.replayed is False
    assert complete.calls == []


async def test_fallback_on_llm_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch(monkeypatch, credentials=True, exc=LLMUnavailableError("cassette miss"))
    adapter = ModelPromptAdapter(_target(replay="fallback"))
    resp = await adapter.call(_case("taped"))
    assert resp.answer == "taped"
    assert resp.replayed is True
    assert resp.latency_ms == 0.0


async def test_fallback_on_unavailable_without_recording(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch(monkeypatch, credentials=True, exc=LLMUnavailableError("nope"))
    model = "openai/gpt-test"
    adapter = ModelPromptAdapter(_target(model=model, replay="fallback"))
    resp = await adapter.call(_case())
    assert resp.error == f"no credentials for model {model} and no recorded output"
    assert resp.replayed is False
    assert "nope" not in (resp.error or "")


async def test_never_calls_model(monkeypatch: pytest.MonkeyPatch) -> None:
    complete = _patch(monkeypatch, credentials=True, text="live")
    adapter = ModelPromptAdapter(_target(replay="never"))
    resp = await adapter.call(_case("taped"))
    assert resp.answer == "live"
    assert resp.replayed is False
    assert resp.contexts is None
    assert resp.error is None
    assert resp.latency_ms >= 0
    assert len(complete.calls) == 1
    _model, messages, kwargs = complete.calls[0]
    assert messages == [{"role": "user", "content": "hi"}]
    assert kwargs["extra"] is None


async def test_never_records_llm_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch(
        monkeypatch, credentials=True, exc=LLMUnavailableError("no credentials for model 'openai/gpt-test'")
    )
    adapter = ModelPromptAdapter(_target(replay="never"))
    resp = await adapter.call(_case("taped"))
    assert resp.replayed is False
    assert resp.error == "no credentials for model 'openai/gpt-test'"


async def test_other_exception_recorded(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch(monkeypatch, exc=RuntimeError("boom"))
    adapter = ModelPromptAdapter(_target(replay="never"))
    resp = await adapter.call(_case())
    assert resp.error == "boom"
    assert resp.replayed is False


async def test_template_rendering(monkeypatch: pytest.MonkeyPatch) -> None:
    complete = _patch(monkeypatch, credentials=True, text="ok")
    target = _target(
        replay="fallback",
        input_messages=[
            Message(role="system", content="Q: {{ item.question }} id={{ case.id }}"),
            Message(role="user", content="{{ input }}"),
            Message(role="user", content="A{{ item.missing }}B{{ nope }}C{{ item.nope.z }}"),
        ],
    )
    case = _case(input='say "hi"', vars={"question": "Why?"})
    adapter = ModelPromptAdapter(target)
    resp = await adapter.call(case)
    assert resp.answer == "ok"
    assert resp.replayed is False
    _model, messages, _kwargs = complete.calls[0]
    assert messages == [
        {"role": "system", "content": "Q: Why? id=c1"},
        {"role": "user", "content": 'say "hi"'},
        {"role": "user", "content": "ABC"},
    ]


async def test_passes_sampling_params(monkeypatch: pytest.MonkeyPatch) -> None:
    complete = _patch(monkeypatch, credentials=True, text="ok")
    target = _target(replay="never", temperature=0.2, max_tokens=16, top_p=0.9, seed=7)
    adapter = ModelPromptAdapter(target)
    await adapter.call(_case())
    kwargs = complete.calls[0][2]
    assert kwargs["temperature"] == 0.2
    assert kwargs["max_tokens"] == 16
    assert kwargs["timeout"] == target.timeout_s
    assert kwargs["retries"] == target.retries
    assert kwargs["extra"] == {"top_p": 0.9, "seed": 7}


async def test_describe_and_make_adapter() -> None:
    target = _target()
    adapter = make_adapter(target)
    assert isinstance(adapter, ModelPromptAdapter)
    assert adapter.describe() == "model_prompt openai/gpt-test"
    async with adapter:
        assert adapter.describe() == "model_prompt openai/gpt-test"
