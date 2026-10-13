from __future__ import annotations

import json

import httpx
import pytest
import respx

from evalcore.adapters import ProbeResult, flatten_paths, probe_endpoint, suggest_paths
from evalcore.suite_io import MissingEnvError

URL = "http://sut.test/ask"


def test_suggest_flat_answer_and_source_dicts() -> None:
    payload = {"answer": "Paris", "sources": [{"text": "France is a country", "id": "doc1"}]}
    assert suggest_paths(payload) == {
        "answer_path": "$.answer",
        "contexts_path": "$.sources[*].text",
        "doc_ids_path": "$.sources[*].id",
    }


def test_suggest_list_of_string_contexts() -> None:
    payload = {"response": "hi", "chunks": ["a", "bb"]}
    assert suggest_paths(payload) == {
        "answer_path": "$.response",
        "contexts_path": "$.chunks[*]",
        "doc_ids_path": None,
    }


def test_suggest_openai_chat_completion() -> None:
    payload = {
        "id": "chatcmpl-" + ("x" * 40),
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": "Hi"},
                "finish_reason": "stop",
            }
        ],
    }
    assert suggest_paths(payload) == {
        "answer_path": "$.choices[0].message.content",
        "contexts_path": None,
        "doc_ids_path": None,
    }


def test_suggest_nested_data_result() -> None:
    payload = {"data": {"result": "ok", "documents": [{"content": "chunk text", "doc_id": "9"}]}}
    assert suggest_paths(payload) == {
        "answer_path": "$.data.result",
        "contexts_path": "$.data.documents[*].content",
        "doc_ids_path": "$.data.documents[*].doc_id",
    }


def test_suggest_output_text_page_content_and_longest_fallback() -> None:
    assert suggest_paths({"output_text": "hello"})["answer_path"] == "$.output_text"
    passages = {"output": "ans", "passages": [{"page_content": "p", "source": "s"}]}
    assert suggest_paths(passages) == {
        "answer_path": "$.output",
        "contexts_path": "$.passages[*].page_content",
        "doc_ids_path": "$.passages[*].source",
    }
    assert suggest_paths({"foo": "short", "bar": "much longer value"})["answer_path"] == "$.bar"


def test_flatten_paths_shapes_and_depth() -> None:
    payload = {
        "answer": "x",
        "sources": [{"text": "t", "id": "1"}],
        "choices": [{"message": {"content": "hi", "role": "assistant"}, "finish_reason": "stop"}],
        "tags": ["a", "b"],
    }
    paths = flatten_paths(payload)
    assert "$.answer" in paths
    assert "$.sources[*].text" in paths
    assert "$.sources[*].id" in paths
    assert "$.choices[0].message.content" in paths
    assert "$.choices[0].finish_reason" in paths
    assert "$.tags[*]" in paths
    assert not any("[*]" in path and "choices" in path for path in paths)

    deep = {"a": {"b": {"c": {"d": {"e": "too deep"}}}}}
    deep_paths = flatten_paths(deep)
    assert "$.a.b.c.d" in deep_paths
    assert not any(path.endswith(".e") or ".e" in path for path in deep_paths)


async def test_probe_endpoint_wires_suggestion_and_body() -> None:
    payload = {"answer": "Paris", "sources": [{"text": "France", "id": "doc1"}]}
    async with respx.mock:
        route = respx.post(URL).mock(return_value=httpx.Response(200, json=payload))
        result = await probe_endpoint(URL)
    assert isinstance(result, ProbeResult)
    assert result.status_code == 200
    assert result.error is None
    assert result.latency_ms >= 0
    assert result.raw == payload
    assert result.suggestion == suggest_paths(payload)
    assert "$.answer" in result.keys
    assert "$.sources[*].text" in result.keys
    sent = route.calls[0].request
    assert sent.headers["content-type"].startswith("application/json")
    assert json.loads(sent.content) == {"question": "What can you help me with?"}


async def test_probe_http_error_does_not_raise() -> None:
    async with respx.mock:
        respx.post(URL).mock(return_value=httpx.Response(503, text="down"))
        result = await probe_endpoint(URL)
    assert result.status_code == 503
    assert result.error == "HTTP 503: down"
    assert result.suggestion["answer_path"] is None


async def test_probe_timeout_and_connection_error() -> None:
    async with respx.mock:
        respx.post(URL).mock(side_effect=httpx.ReadTimeout("timed out"))
        timed = await probe_endpoint(URL, timeout=30.0)
    assert timed.status_code is None
    assert timed.error == "timeout after 30.0s"

    async with respx.mock:
        respx.post(URL).mock(side_effect=httpx.ConnectError("connection refused"))
        refused = await probe_endpoint(URL)
    assert refused.error is not None
    assert refused.error.startswith("connection error:")
    assert "connection refused" in refused.error


async def test_probe_env_interpolation(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SUT_HOST", "sut.test")
    monkeypatch.setenv("SUT_TOKEN", "sekret")
    monkeypatch.delenv("SUT_OPTIONAL", raising=False)
    async with respx.mock:
        route = respx.post("http://sut.test/ask").mock(
            return_value=httpx.Response(200, json={"answer": "ok"})
        )
        result = await probe_endpoint(
            "http://${SUT_HOST}/ask",
            headers={"Authorization": "Bearer ${SUT_TOKEN}", "X-Mode": "${SUT_OPTIONAL:-anon}"},
        )
    assert result.error is None
    assert result.suggestion["answer_path"] == "$.answer"
    request = route.calls[0].request
    assert request.headers["authorization"] == "Bearer sekret"
    assert request.headers["x-mode"] == "anon"


async def test_probe_missing_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("EVALCORE_PROBE_MISSING_HOST", raising=False)
    with pytest.raises(MissingEnvError, match="EVALCORE_PROBE_MISSING_HOST"):
        await probe_endpoint("http://${EVALCORE_PROBE_MISSING_HOST}/x")
