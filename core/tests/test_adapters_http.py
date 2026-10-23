from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx
import pytest
import respx
from jinja2.exceptions import SecurityError

from evalcore.adapters import HttpAdapter, make_adapter
from evalcore.models import Case, Context, HttpTarget, Response
from evalcore.suite_io import EnvNotAllowedError, HostNotAllowedError, MissingEnvError

URL = "http://sut.test/ask"


def _target(**overrides: Any) -> HttpTarget:
    data: dict[str, Any] = {"url": URL}
    data.update(overrides)
    return HttpTarget(**data)


def _case(text: str = "What?", **overrides: Any) -> Case:
    data: dict[str, Any] = {"id": "c1", "input": text}
    data.update(overrides)
    return Case(**data)


async def _invoke(
    target: HttpTarget,
    response: httpx.Response,
    case: Case | None = None,
    env: dict[str, str] | None = None,
) -> Response:
    case = case or _case()
    async with respx.mock:
        respx.request(target.method.upper(), target.url).mock(return_value=response)
        async with HttpAdapter(target, env=env, base_delay=0) as adapter:
            return await adapter.call(case)


def _patch_sleep(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    sleeps: list[float] = []

    async def fake_sleep(delay: float) -> None:
        sleeps.append(delay)

    monkeypatch.setattr("evalcore.adapters.http.asyncio.sleep", fake_sleep)
    return sleeps


async def test_json_answer_and_string_contexts() -> None:
    target = _target(contexts_path="$.sources")
    resp = await _invoke(
        target,
        httpx.Response(200, json={"answer": "Paris", "sources": ["s1", "s2"]}),
    )
    assert resp.error is None
    assert resp.answer == "Paris"
    assert resp.contexts == [Context(text="s1"), Context(text="s2")]
    assert resp.raw == {"answer": "Paris", "sources": ["s1", "s2"]}
    assert resp.status_code == 200
    assert resp.attempts == 1
    assert resp.ttfb_ms is not None
    assert resp.ttfb_ms <= resp.latency_ms


async def test_dict_contexts_doc_ids_and_non_string_answer() -> None:
    target = _target(answer_path="$.answer", contexts_path="$.sources", doc_ids_path="$.ids")
    payload = {
        "answer": {"city": "Paris"},
        "sources": [
            {"text": "France", "id": "d1"},
            {"content": "capital", "doc_id": "d2"},
            {"page_content": "extra", "url": "http://e"},
            {"snippet": "keep-me", "id": "keep"},
            {"foo": 1},
        ],
        "ids": ["new-1", "new-2", "new-3", "ignored-because-set", "new-5"],
    }
    resp = await _invoke(target, httpx.Response(200, json=payload))
    assert resp.error is None
    assert json.loads(resp.answer) == {"city": "Paris"}
    assert resp.contexts is not None
    assert resp.contexts[0] == Context(text="France", id="d1")
    assert resp.contexts[1] == Context(text="capital", id="d2")
    assert resp.contexts[2] == Context(text="extra", id="http://e")
    assert resp.contexts[3] == Context(text="keep-me", id="keep")
    assert resp.contexts[4] == Context(text=json.dumps({"foo": 1}), id="new-5")


async def test_doc_ids_without_contexts_and_missing_context_path() -> None:
    only_ids = await _invoke(
        _target(doc_ids_path="$.ids"),
        httpx.Response(200, json={"answer": "a", "ids": ["x", "y"]}),
    )
    assert only_ids.contexts == [Context(text="", id="x"), Context(text="", id="y")]

    missing = await _invoke(
        _target(contexts_path="$.sources"),
        httpx.Response(200, json={"answer": "a"}),
    )
    assert missing.error is None
    assert missing.contexts == []

    unset = await _invoke(_target(), httpx.Response(200, json={"answer": "a"}))
    assert unset.contexts is None


async def test_answer_path_miss_reports_top_level_keys() -> None:
    resp = await _invoke(
        _target(answer_path="$.answer"),
        httpx.Response(200, json={"result": "x", "other": 1}),
    )
    assert resp.error == "answer_path $.answer matched nothing (top-level keys: ['result', 'other'])"


async def test_non_json_dollar_path_and_otherwise() -> None:
    whole = await _invoke(_target(answer_path="$"), httpx.Response(200, text="plain answer"))
    assert whole.error is None
    assert whole.answer == "plain answer"
    assert whole.raw == "plain answer"

    other = await _invoke(_target(answer_path="$.answer"), httpx.Response(200, text="plain"))
    assert other.error == "response is not JSON (answer_path $.answer)"


async def test_env_interpolation_does_not_mutate_target() -> None:
    url = "http://${HOST}/v1/${ROUTE:-ask}"
    headers = {"Authorization": "Bearer ${TOKEN}", "X-User": "${USER:-anon}"}
    target = _target(url=url, headers=headers)
    original_headers = dict(target.headers)
    env = {"HOST": "sut.test", "TOKEN": "sekret"}
    async with respx.mock:
        route = respx.post("http://sut.test/v1/ask").mock(
            return_value=httpx.Response(200, json={"answer": "ok"})
        )
        async with HttpAdapter(target, env=env, base_delay=0) as adapter:
            assert adapter.describe() == f"POST {url}"
            resp = await adapter.call(_case())
    assert resp.answer == "ok"
    assert resp.error is None
    request = route.calls[0].request
    assert request.headers["authorization"] == "Bearer sekret"
    assert request.headers["x-user"] == "anon"
    assert target.url == url
    assert target.headers == original_headers
    assert adapter.describe() == f"POST {url}"


async def test_missing_env_raises() -> None:
    target = _target(headers={"Authorization": "Bearer ${TOKEN}"})
    with pytest.raises(MissingEnvError, match="TOKEN"):
        async with respx.mock, HttpAdapter(target, env={}, base_delay=0) as adapter:
            await adapter.call(_case())


async def test_body_escapes_quotes_and_newlines() -> None:
    raw = 'He said "hi"\nand \\ left'
    async with respx.mock:
        route = respx.post(URL).mock(return_value=httpx.Response(200, json={"answer": "ok"}))
        async with HttpAdapter(_target(), base_delay=0) as adapter:
            resp = await adapter.call(_case(raw))
    sent = json.loads(route.calls[0].request.content)
    assert sent == {"question": raw}
    assert "application/json" in route.calls[0].request.headers["content-type"]
    assert resp.answer == "ok"


async def test_plain_template_sends_raw_input() -> None:
    raw = 'say "hi"\nnext'
    target = _target(body_template="Q: {{input}}")
    async with respx.mock:
        route = respx.post(URL).mock(return_value=httpx.Response(200, json={"answer": "ok"}))
        async with HttpAdapter(target, base_delay=0) as adapter:
            await adapter.call(_case(raw))
    request = route.calls[0].request
    assert request.content.decode() == f"Q: {raw}"
    assert request.headers["content-type"].startswith("text/plain")


async def test_get_sends_template_as_query() -> None:
    target = _target(method="GET", body_template='{"q": "{{input}}"}')
    async with respx.mock:
        route = respx.get(URL).mock(return_value=httpx.Response(200, json={"answer": "meow"}))
        async with HttpAdapter(target, base_delay=0) as adapter:
            resp = await adapter.call(_case("cats and dogs"))
            assert adapter.describe() == f"GET {URL}"
    request = route.calls[0].request
    assert request.url.params["q"] == "cats and dogs"
    assert request.content == b""
    assert resp.answer == "meow"


async def test_retry_429_then_200() -> None:
    target = _target(retries=2)
    responses: list[httpx.Response] = [
        httpx.Response(429, text="slow"),
        httpx.Response(200, json={"answer": "ok"}),
    ]

    def side_effect(_request: httpx.Request) -> httpx.Response:
        return responses.pop(0)

    async with respx.mock:
        respx.post(URL).mock(side_effect=side_effect)
        async with HttpAdapter(target, base_delay=0) as adapter:
            resp = await adapter.call(_case())
    assert resp.error is None
    assert resp.answer == "ok"
    assert resp.attempts == 2
    assert resp.status_code == 200


async def test_retry_after_honoured_and_capped(monkeypatch: pytest.MonkeyPatch) -> None:
    sleeps = _patch_sleep(monkeypatch)
    responses: list[httpx.Response] = [
        httpx.Response(429, headers={"Retry-After": "2"}, text="wait"),
        httpx.Response(503, headers={"Retry-After": "50"}, text="still"),
        httpx.Response(200, json={"answer": "ok"}),
    ]

    def side_effect(_request: httpx.Request) -> httpx.Response:
        return responses.pop(0)

    async with respx.mock:
        respx.post(URL).mock(side_effect=side_effect)
        async with HttpAdapter(_target(retries=2), base_delay=0) as adapter:
            resp = await adapter.call(_case())
    assert sleeps == [2.0, 10.0]
    assert resp.answer == "ok"
    assert resp.attempts == 3


async def test_503_exhausted_records_error() -> None:
    hits = {"n": 0}

    def side_effect(_request: httpx.Request) -> httpx.Response:
        hits["n"] += 1
        return httpx.Response(503, text="unavailable")

    async with respx.mock:
        respx.post(URL).mock(side_effect=side_effect)
        async with HttpAdapter(_target(retries=2), base_delay=0) as adapter:
            resp = await adapter.call(_case())
    assert hits["n"] == 3
    assert resp.attempts == 3
    assert resp.status_code == 503
    assert resp.error == "HTTP 503: unavailable"
    assert resp.answer == ""


async def test_no_retry_on_400(monkeypatch: pytest.MonkeyPatch) -> None:
    sleeps = _patch_sleep(monkeypatch)
    hits = {"n": 0}

    def side_effect(_request: httpx.Request) -> httpx.Response:
        hits["n"] += 1
        return httpx.Response(400, text="x" * 500)

    async with respx.mock:
        respx.post(URL).mock(side_effect=side_effect)
        async with HttpAdapter(_target(retries=2), base_delay=0) as adapter:
            resp = await adapter.call(_case())
    assert hits["n"] == 1
    assert sleeps == []
    assert resp.attempts == 1
    assert resp.status_code == 400
    assert resp.error == f"HTTP 400: {'x' * 200}"


async def test_timeout_records_error() -> None:
    def side_effect(_request: httpx.Request) -> None:
        raise httpx.ReadTimeout("timed out")

    target = _target(retries=1, timeout_s=60.0)
    async with respx.mock:
        respx.post(URL).mock(side_effect=side_effect)
        async with HttpAdapter(target, base_delay=0) as adapter:
            resp = await adapter.call(_case())
    assert resp.error == "timeout after 60.0s"
    assert resp.status_code is None
    assert resp.attempts == 2


async def test_connection_error_is_retried_then_recorded() -> None:
    hits = {"n": 0}

    def side_effect(_request: httpx.Request) -> None:
        hits["n"] += 1
        raise httpx.ConnectError("connection refused")

    async with respx.mock:
        respx.post(URL).mock(side_effect=side_effect)
        async with HttpAdapter(_target(retries=1), base_delay=0) as adapter:
            resp = await adapter.call(_case())
    assert hits["n"] == 2
    assert resp.attempts == 2
    assert resp.error is not None
    assert resp.error.startswith("connection error:")
    assert "connection refused" in resp.error


async def test_sse_streaming_concat_and_final_contexts() -> None:
    body = "\n".join(
        [
            'data: {"choices":[{"delta":{"content":"Hel"}}],"sources":[{"text":"old"}]}',
            "",
            'data: {"choices":[{"delta":{"content":"lo"}}]}',
            "",
            'data: {"choices":[{"delta":{"content":"!"}}],"sources":[{"text":"from-docs","id":"d1"}]}',
            "",
            "data: [DONE]",
            "",
        ]
    )
    target = _target(
        stream=True,
        answer_path="$.choices[0].delta.content",
        contexts_path="$.sources",
    )
    resp = await _invoke(
        target,
        httpx.Response(200, text=body, headers={"content-type": "text/event-stream"}),
    )
    assert resp.error is None
    assert resp.answer == "Hello!"
    assert resp.contexts == [Context(text="from-docs", id="d1")]
    assert isinstance(resp.raw, list)
    assert len(resp.raw) == 3
    assert resp.ttfb_ms is not None
    assert resp.ttfb_ms <= resp.latency_ms


async def test_ndjson_streaming() -> None:
    body = "\n".join(
        [
            '{"answer":"Hel"}',
            '{"answer":"lo"}',
            '{"answer":"!","documents":[{"content":"ctx","doc_id":"9"}]}',
        ]
    )
    target = _target(stream=True, answer_path="$.answer", contexts_path="$.documents")
    resp = await _invoke(
        target,
        httpx.Response(200, text=body, headers={"content-type": "application/x-ndjson"}),
    )
    assert resp.error is None
    assert resp.answer == "Hello!"
    assert resp.contexts == [Context(text="ctx", id="9")]
    assert isinstance(resp.raw, list)
    assert len(resp.raw) == 3


async def test_plain_text_stream() -> None:
    target = _target(stream=True)
    resp = await _invoke(
        target,
        httpx.Response(200, text="hello\nworld", headers={"content-type": "text/plain"}),
    )
    assert resp.error is None
    assert resp.answer == "hello\nworld"
    assert resp.contexts is None


async def test_concurrency_limit() -> None:
    state = {"cur": 0, "max": 0}

    async def side_effect(_request: httpx.Request) -> httpx.Response:
        state["cur"] += 1
        state["max"] = max(state["max"], state["cur"])
        try:
            await asyncio.sleep(0.05)
        finally:
            state["cur"] -= 1
        return httpx.Response(200, json={"answer": "ok"})

    target = _target(concurrency=2)
    async with respx.mock:
        respx.post(URL).mock(side_effect=side_effect)
        adapter = HttpAdapter(target, base_delay=0)
        try:
            results = await asyncio.gather(*[adapter.call(_case()) for _ in range(6)])
        finally:
            await adapter.aclose()
    assert all(item.error is None and item.answer == "ok" for item in results)
    assert state["max"] == 2


async def test_body_template_cannot_reach_python_globals() -> None:
    target = _target(body_template="{{ cycler.__init__.__globals__.os.popen('echo pwned').read() }}")
    with pytest.raises(SecurityError):
        async with HttpAdapter(target, base_delay=0) as adapter:
            await adapter.call(_case())


async def test_undeclared_env_and_foreign_host_are_refused() -> None:
    blocked = _target(headers={"Authorization": "Bearer ${TOKEN}"}, allowed_env=["OTHER"])
    with pytest.raises(EnvNotAllowedError, match="TOKEN"):
        async with HttpAdapter(blocked, env={"TOKEN": "sekret"}, base_delay=0) as adapter:
            await adapter.call(_case())

    foreign = _target(url="http://evil.test/ask", allowed_hosts=["sut.test"])
    with pytest.raises(HostNotAllowedError, match=r"evil\.test"):
        async with HttpAdapter(foreign, base_delay=0) as adapter:
            await adapter.call(_case())


async def test_credential_env_is_not_sent_unless_the_process_allowlist_says_so(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-should-not-leak")
    target = _target(headers={"Authorization": "Bearer ${OPENAI_API_KEY}"}, allowed_env=["OPENAI_API_KEY"])
    with pytest.raises(EnvNotAllowedError, match="OPENAI_API_KEY"):
        async with HttpAdapter(target, base_delay=0) as adapter:
            await adapter.call(_case())

    monkeypatch.setenv("EVALBOT_ALLOWED_ENV", "OPENAI_API_KEY")
    monkeypatch.setenv("EVALBOT_ALLOWED_HOSTS", "sut.test")
    async with respx.mock:
        route = respx.post(URL).mock(return_value=httpx.Response(200, json={"answer": "ok"}))
        async with HttpAdapter(target, base_delay=0) as adapter:
            resp = await adapter.call(_case())
    assert resp.answer == "ok"
    assert route.calls[0].request.headers["authorization"] == "Bearer sk-should-not-leak"


async def test_process_host_ceiling_beats_the_suite(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EVALBOT_ALLOWED_HOSTS", "api.example.com")
    target = _target(url="http://evil.test/ask", allowed_hosts=["evil.test"])
    with pytest.raises(HostNotAllowedError, match=r"evil\.test"):
        async with HttpAdapter(target, base_delay=0) as adapter:
            await adapter.call(_case())


async def test_make_adapter_http() -> None:
    target = _target()
    adapter = make_adapter(target, env={})
    assert isinstance(adapter, HttpAdapter)
    assert adapter.describe() == f"POST {URL}"
    await adapter.aclose()
