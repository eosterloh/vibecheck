"""HTTP tests for the Parcelpath docs assistant. Settings are built in-process, not from the environment."""

from __future__ import annotations

import json
import re
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from rag_app.answerer import EMBELLISHMENTS, REFUSAL
from rag_app.app import create_app
from rag_app.config import Settings
from rag_app.retriever import Retriever

ROOT = Path(__file__).resolve().parents[1]
_ID_RE = re.compile(r"^docs/[a-z_]+\.md#L\d+-L\d+$")

# Paraphrases. Each expected fragment is a fact from the docs, not a copy of the question.
CASES: list[tuple[str, str]] = [
    ("What's the refund window for annual plans?", "30 days"),
    ("Can a monthly plan be refunded?", "do not qualify for a refund"),
    ("How much does the Starter plan cost per month?", "$19 per month"),
    ("How much does the Growth plan cost per month?", "$79 per month"),
    ("How much does the Scale plan cost per month?", "$249 per month"),
    ("Are 2 months free on annual billing?", "2 months free"),
    ("How many tracked orders does the Growth plan include per month?", "10000"),
    ("What is the Starter plan API rate limit in requests per minute?", "30 requests per minute"),
    ("What is the Growth plan API rate limit in requests per minute?", "120 requests per minute"),
    ("Which order status endpoint returns JSON with a status field?", "GET /v1/orders/{id}"),
    ("How many times are webhooks retried over 24 hours?", "8 times"),
    ("Which header carries the HMAC-SHA256 webhook signature?", "X-Parcelpath-Signature"),
    ("Which plan includes SAML SSO?", "Scale"),
    ("For how many months are tracking events kept?", "18 months"),
    ("Is 2FA with TOTP required on the Scale plan?", "2FA"),
    ("How often do Shopify orders sync?", "2 minutes"),
    ("Which WooCommerce plugin version is required?", "2.4"),
    ("How does BigCommerce connect?", "single-click"),
    ("How many times is a failed card retried?", "3 times"),
    ("What is the minimum password length in characters?", "12 characters"),
    ("How many single-use recovery codes does an account owner receive?", "8 single-use"),
    ("How long does a signed-in session last?", "12 hours"),
    ("Which carriers can Parcelpath send tracking for?", "USPS"),
    ("Which region is the default for data residency?", "us-east-1"),
    ("What is the support email address?", "support@parcelpath.com"),
]


def _settings(**overrides: object) -> Settings:
    base: dict[str, object] = {"noise": 0.0, "seed": 1, "base_latency_ms": "0-0"}
    base.update(overrides)
    return Settings(**base)  # type: ignore[arg-type]


def _client(**overrides: object) -> TestClient:
    return TestClient(create_app(_settings(**overrides)))


def _sentences(text: str) -> list[str]:
    return [part for part in re.split(r"(?<=[.!?])\s+(?=[A-Z])", text.strip()) if part.strip()]


def _assert_source_lines(sources: list[dict[str, str]]) -> None:
    assert sources
    for source in sources:
        assert _ID_RE.fullmatch(source["id"])
        assert source["id"].startswith(f"{source['path']}#L")
        start_s, end_s = source["id"].split("#L", 1)[1].split("-L")
        start, end = int(start_s), int(end_s)
        file_lines = (ROOT / source["path"]).read_text(encoding="utf-8").splitlines()
        rebuilt = "\n".join(file_lines[start - 1 : end]).strip()
        assert rebuilt == source["text"].strip()


def test_refund_window_and_source_lines() -> None:
    body = _client().post("/ask", json={"question": "What's the refund window for annual plans?"}).json()
    assert "30 days" in body["answer"]
    assert body["model"] == "parcelpath-offline-standard"
    _assert_source_lines(body["sources"])


def test_out_of_scope_refused_when_grounded_and_answered_when_degraded() -> None:
    question = {"question": "What's the weather in Denver?"}
    grounded = _client().post("/ask", json=question).json()
    assert grounded["answer"] == REFUSAL
    degraded = _client(prompt="degraded").post("/ask", json=question).json()
    assert degraded["answer"] != REFUSAL
    assert "couldn't find that" not in degraded["answer"].lower()


def test_degraded_adds_unsupported_sentence() -> None:
    client = _client(prompt="degraded")
    hits = 0
    for question, _expected in CASES[:10]:
        answer = client.post("/ask", json={"question": question}).json()["answer"]
        if any(sentence in answer for sentence in EMBELLISHMENTS):
            hits += 1
    assert hits >= 1


def test_top_k_returns_one_source() -> None:
    body = (
        _client(top_k=1).post("/ask", json={"question": "What's the refund window for annual plans?"}).json()
    )
    assert len(body["sources"]) == 1
    assert body["variant"]["top_k"] == 1


def test_small_model_returns_one_sentence() -> None:
    answer = (
        _client(model="small")
        .post("/ask", json={"question": "How much does the Starter plan cost per month?"})
        .json()["answer"]
    )
    assert len(_sentences(answer)) == 1
    assert answer.count("...") <= 1


def test_sleep_adds_latency() -> None:
    client = _client(sleep_ms=200)
    started = time.perf_counter()
    response = client.post("/ask", json={"question": "What's the refund window for annual plans?"})
    elapsed = time.perf_counter() - started
    assert response.status_code == 200
    assert elapsed >= 0.2


def test_stream_matches_ask() -> None:
    question = {"question": "What's the refund window for annual plans?"}
    client = _client()
    answer = client.post("/ask", json=question).json()["answer"]
    streamed = client.post("/ask/stream", json=question)
    assert streamed.status_code == 200
    deltas: list[str] = []
    saw_sources = False
    saw_done = False
    for line in streamed.text.splitlines():
        if not line.startswith("data: "):
            continue
        data = line.removeprefix("data: ")
        if data == "[DONE]":
            saw_done = True
            continue
        payload = json.loads(data)
        if "delta" in payload:
            deltas.append(payload["delta"])
        if "sources" in payload:
            saw_sources = True
            _assert_source_lines(payload["sources"])
    assert saw_sources and saw_done
    assert "".join(deltas) == answer


def test_health_and_missing_question() -> None:
    client = _client()
    health = client.get("/health").json()
    assert health["ok"] is True
    assert health["chunks"] > 0
    assert "top_k" in health["variant"]
    missing = client.post("/ask", json={})
    assert missing.status_code == 422


def test_grounded_answers_cover_key_facts() -> None:
    client = _client()
    hits = 0
    for question, expected in CASES:
        answer = client.post("/ask", json={"question": question}).json()["answer"]
        if answer != REFUSAL and expected in answer:
            hits += 1
    assert hits >= 20


def test_noop_matches_grounded() -> None:
    question = {"question": "What's the refund window for annual plans?"}
    assert (
        _client().post("/ask", json=question).json()["answer"]
        == _client(noop=True).post("/ask", json=question).json()["answer"]
    )


def test_every_chunk_reproduces_its_lines() -> None:
    retriever = Retriever(_settings().docs_dir)
    assert len(retriever.chunks) >= 8
    for chunk in retriever.chunks:
        assert _ID_RE.fullmatch(chunk.id)
        file_lines = (ROOT / chunk.path).read_text(encoding="utf-8").splitlines()
        rebuilt = "\n".join(file_lines[chunk.line_start - 1 : chunk.line_end]).strip()
        assert rebuilt == chunk.text.strip()


def test_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        "TOP_K",
        "PROMPT",
        "MODEL",
        "SLEEP_MS",
        "NOOP",
        "NOISE",
        "BASE_LATENCY_MS",
        "SEED",
        "DOCS_DIR",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("TOP_K", "1")
    monkeypatch.setenv("PROMPT", "degraded")
    monkeypatch.setenv("MODEL", "small")
    monkeypatch.setenv("SLEEP_MS", "500")
    monkeypatch.setenv("NOOP", "1")
    monkeypatch.setenv("SEED", "7")
    settings = Settings.from_env()
    assert settings.top_k == 1
    assert settings.prompt == "degraded"
    assert settings.model == "small"
    assert settings.sleep_ms == 500
    assert settings.noop is True
    assert settings.seed == 7
    assert settings.noise == 0.08
