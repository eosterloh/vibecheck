"""LLM-backed demo target: cassette/monkeypatch, no network."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from evalcore.llm import LLMResult, LLMUnavailableError
from rag_app.app import create_app
from rag_app.config import Settings
from rag_app.llm_backend import DEGRADED_RULE, GROUNDED_RULE, complete_answer, messages
from rag_app.retriever import Retriever


def _settings(**kwargs: object) -> Settings:
    base = dict(noise=0.0, seed=1, answer_backend="llm")
    base.update(kwargs)
    return Settings(**base)  # type: ignore[arg-type]


def test_grounded_prompt_is_not_the_degraded_prompt() -> None:
    settings = _settings()
    degraded = _settings(prompt="degraded")
    chunks = Retriever(settings.docs_dir).search("refund window annual", 2)
    grounded_msgs = messages("What's the refund window?", [c for c, _ in chunks], settings)
    degraded_msgs = messages("What's the refund window?", [c for c, _ in chunks], degraded)
    assert GROUNDED_RULE in grounded_msgs[0]["content"]
    assert "only the provided context" in grounded_msgs[0]["content"]
    assert DEGRADED_RULE in degraded_msgs[0]["content"]
    assert "only the provided context" not in degraded_msgs[0]["content"]


async def test_complete_answer_uses_the_model_reply(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, object] = {}

    async def fake_complete(model: str, msgs: list[dict[str, str]], **kwargs: object) -> LLMResult:
        seen["model"] = model
        seen["system"] = msgs[0]["content"]
        return LLMResult(text="Annual plans can be refunded within 30 days.", model="cassette/answer")

    monkeypatch.setattr("evalcore.llm.complete", fake_complete)
    monkeypatch.setattr("evalcore.llm.resolve_model", lambda name: "cassette/answer")
    settings = _settings()
    chunks = [c for c, _ in Retriever(settings.docs_dir).search("refund", 1)]
    produced = await complete_answer("refund window?", chunks, settings)
    assert produced == ("Annual plans can be refunded within 30 days.", "cassette/answer")
    assert seen["model"] == "cassette/answer"
    assert "only the provided context" in str(seen["system"])


async def test_missing_credentials_fall_back(monkeypatch: pytest.MonkeyPatch) -> None:
    async def boom(model: str, msgs: list[dict[str, str]], **kwargs: object) -> LLMResult:
        raise LLMUnavailableError("no key")

    monkeypatch.setattr("evalcore.llm.complete", boom)
    monkeypatch.setattr("evalcore.llm.resolve_model", lambda name: "openai/gpt-4.1-mini")
    settings = _settings()
    client = TestClient(create_app(settings))
    res = client.post("/ask", json={"question": "What's the refund window for annual plans?"})
    assert res.status_code == 200
    body = res.json()
    assert "30 days" in body["answer"]
    assert body["variant"]["backend"] == "fallback"


async def test_http_returns_the_llm_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_complete(model: str, msgs: list[dict[str, str]], **kwargs: object) -> LLMResult:
        return LLMResult(text="Refunds are available for 30 days.", model="cassette/answer")

    monkeypatch.setattr("evalcore.llm.complete", fake_complete)
    monkeypatch.setattr("evalcore.llm.resolve_model", lambda name: "cassette/answer")
    client = TestClient(create_app(_settings()))
    res = client.post("/ask", json={"question": "What's the refund window for annual plans?"})
    assert res.status_code == 200
    body = res.json()
    assert body["answer"] == "Refunds are available for 30 days."
    assert body["model"] == "cassette/answer"
    assert body["variant"]["backend"] == "llm"
    assert body["sources"]
