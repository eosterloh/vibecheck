"""HTTP endpoint adapter, response mapping and probe heuristics."""

from __future__ import annotations

import asyncio
import json
import re
import time
from collections.abc import Mapping
from types import TracebackType
from typing import Any, Self

import httpx
from jinja2 import ChainableUndefined
from jinja2.sandbox import SandboxedEnvironment
from jsonpath_ng.ext import parse
from pydantic import BaseModel, ConfigDict, Field

from ..models import Case, Context, HttpTarget, Response
from ..suite_io import resolve_outbound

_RAW_TEXT_LIMIT = 10_000
_RAW_EVENT_LIMIT = 200
_ERROR_BODY_CHARS = 200
_RETRY_AFTER_CAP_S = 10.0
_MAX_DEPTH = 4
_SUGGEST_DEPTH = 3

_TEXT_KEYS = ("text", "content", "page_content", "chunk", "snippet", "body")
_ID_KEYS = ("id", "doc_id", "source", "path", "url", "uri")
_SUGGEST_DOC_KEYS = ("id", "doc_id", "source", "path", "url")
_ANSWER_NAMES = (
    "answer",
    "output",
    "output_text",
    "response",
    "text",
    "content",
    "message",
    "completion",
    "result",
)
_CONTEXT_NAMES = (
    "sources",
    "contexts",
    "context",
    "documents",
    "docs",
    "chunks",
    "citations",
    "references",
    "passages",
    "results",
    "retrieved",
)
_CHOICE_KEYS = frozenset({"choices"})
_ANSWER_RANK = {name: index for index, name in enumerate(_ANSWER_NAMES)}
_CONTEXT_RANK = {name: index for index, name in enumerate(_CONTEXT_NAMES)}
_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")

_JINJA = SandboxedEnvironment(undefined=ChainableUndefined, autoescape=False)
_PATH_CACHE: dict[str, Any] = {}


class ProbeResult(BaseModel):
    """One unauthenticated sample call plus a guess at where the fields live."""

    model_config = ConfigDict(extra="forbid")

    status_code: int | None = None
    latency_ms: float = 0.0
    raw: Any = None
    keys: list[str] = Field(default_factory=list)
    suggestion: dict[str, str | None] = Field(default_factory=lambda: _blank_suggestion())
    error: str | None = None


def _blank_suggestion() -> dict[str, str | None]:
    return {"answer_path": None, "contexts_path": None, "doc_ids_path": None}


def _compiled(path: str) -> Any:
    cached = _PATH_CACHE.get(path)
    if cached is None:
        cached = parse(path)
        _PATH_CACHE[path] = cached
    return cached


def _elapsed_ms(start: float) -> float:
    return (time.perf_counter() - start) * 1000.0


def _loads(text: str) -> tuple[bool, Any]:
    try:
        return True, json.loads(text)
    except json.JSONDecodeError:
        return False, None


def _decode(body: bytes) -> str:
    return body.decode("utf-8", errors="replace")


def _stringify(value: Any) -> str:
    if isinstance(value, str):
        return value
    return json.dumps(value)


def _http_error(status: int, body: bytes) -> str:
    text = _decode(body)
    return f"HTTP {status}: {text[:_ERROR_BODY_CHARS]}"


def _raw_document(body: bytes) -> Any:
    text = _decode(body)
    ok, parsed = _loads(text)
    if ok:
        return parsed
    return text[:_RAW_TEXT_LIMIT]


def _has_header(headers: Mapping[str, str], name: str) -> bool:
    target = name.lower()
    return any(key.lower() == target for key in headers)


def _json_template(template: str) -> bool:
    stripped = template.strip()
    return bool(stripped) and stripped[0] in "{["


def _render_body(template: str, input_text: str, item: dict[str, Any], case: dict[str, Any]) -> str:
    """Render a body template.

    When the template is JSON, ``input`` is the JSON-escaped input without surrounding
    quotes so ``{"question": "{{input}}"}`` stays valid for quotes and newlines.
    """
    escaped = json.dumps(input_text)[1:-1]
    variables = {
        "input": escaped if _json_template(template) else input_text,
        "input_raw": input_text,
        "input_json": json.dumps(input_text),
        "item": item,
        "case": case,
    }
    return _JINJA.from_string(template).render(**variables)


def _as_params(data: dict[str, Any]) -> dict[str, str]:
    params: dict[str, str] = {}
    for key, value in data.items():
        if value is None:
            continue
        if isinstance(value, str):
            params[str(key)] = value
        elif isinstance(value, bool):
            params[str(key)] = "true" if value else "false"
        elif isinstance(value, (int, float)):
            params[str(key)] = str(value)
        else:
            params[str(key)] = json.dumps(value)
    return params


class _Prepared:
    __slots__ = ("content", "headers", "json_body", "method", "params", "send_json", "timeout")

    def __init__(
        self,
        method: str,
        headers: dict[str, str],
        timeout: httpx.Timeout,
        *,
        params: dict[str, str] | None = None,
        json_body: Any = None,
        content: str | None = None,
        send_json: bool = False,
    ) -> None:
        self.method = method
        self.headers = headers
        self.timeout = timeout
        self.params = params
        self.json_body = json_body
        self.content = content
        self.send_json = send_json


def _prepare_request(
    method: str,
    template: str,
    input_text: str,
    item: dict[str, Any],
    case: dict[str, Any],
    headers: Mapping[str, str],
    timeout_s: float,
) -> _Prepared:
    rendered = _render_body(template, input_text, item, case)
    prepared_headers = dict(headers)
    ok, parsed = _loads(rendered)
    upper = method.upper()
    timeout = httpx.Timeout(timeout_s)
    if upper == "GET":
        params = _as_params(parsed) if ok and isinstance(parsed, dict) else None
        return _Prepared(upper, prepared_headers, timeout, params=params)
    if ok:
        return _Prepared(upper, prepared_headers, timeout, json_body=parsed, send_json=True)
    if not _has_header(prepared_headers, "content-type"):
        prepared_headers["Content-Type"] = "text/plain; charset=utf-8"
    return _Prepared(upper, prepared_headers, timeout, content=rendered)


def _retryable_status(status: int) -> bool:
    return status == 429 or 500 <= status <= 599


def _retry_after_delay(raw: str | None) -> float | None:
    if raw is None:
        return None
    try:
        return float(raw)
    except ValueError:
        return None


def _flat_values(data: Any, path: str) -> list[Any]:
    values: list[Any] = []
    for datum in _compiled(path).find(data):
        value = datum.value
        if isinstance(value, list):
            values.extend(value)
        else:
            values.append(value)
    return values


def _to_context(value: Any) -> Context:
    if isinstance(value, str):
        return Context(text=value)
    if isinstance(value, dict):
        text: str | None = None
        for key in _TEXT_KEYS:
            if key in value and value[key] is not None:
                text = _stringify(value[key])
                break
        if text is None:
            text = json.dumps(value)
        ident: str | None = None
        for key in _ID_KEYS:
            if key in value and value[key] is not None:
                ident = str(value[key])
                break
        return Context(text=text, id=ident)
    return Context(text=_stringify(value))


def _assign_ids(contexts: list[Context] | None, ids: list[Any]) -> list[Context]:
    str_ids = [str(value) for value in ids if value is not None]
    if not str_ids:
        return list(contexts or [])
    if not contexts:
        return [Context(text="", id=ident) for ident in str_ids]
    if len(str_ids) != len(contexts):
        return list(contexts)
    updated: list[Context] = []
    for ctx, ident in zip(contexts, str_ids, strict=True):
        if ctx.id is None:
            updated.append(ctx.model_copy(update={"id": ident}))
        else:
            updated.append(ctx)
    return updated


def _assemble_contexts(
    data: Any, contexts_path: str | None, doc_ids_path: str | None
) -> list[Context] | None:
    if contexts_path is None and doc_ids_path is None:
        return None
    contexts: list[Context] | None = None
    if contexts_path is not None:
        contexts = [_to_context(value) for value in _flat_values(data, contexts_path) if value is not None]
    if doc_ids_path is None:
        return contexts
    ids = _flat_values(data, doc_ids_path)
    if ids:
        return _assign_ids(contexts, ids)
    return contexts if contexts is not None else []


def _first_answer(data: Any, path: str) -> tuple[str, str | None]:
    found = _compiled(path).find(data)
    if not found:
        keys = list(data.keys()) if isinstance(data, dict) else []
        return "", f"answer_path {path} matched nothing (top-level keys: {keys})"
    return _stringify(found[0].value), None


def _stream_piece(data: Any, path: str) -> str | None:
    found = _compiled(path).find(data)
    if not found:
        return None
    parts: list[str] = []
    for datum in found:
        value = datum.value
        if isinstance(value, str):
            parts.append(value)
        elif value is not None:
            parts.append(json.dumps(value))
    return "".join(parts)


def _matches(data: Any, path: str) -> bool:
    return bool(_compiled(path).find(data))


def _first_line(lines: list[str]) -> str:
    for line in lines:
        stripped = line.strip()
        if stripped:
            return stripped
    return ""


def _is_json_line(text: str) -> bool:
    ok, _parsed = _loads(text)
    return ok


def _stream_kind(content_type: str, lines: list[str]) -> str:
    if "text/event-stream" in content_type.lower() or _first_line(lines).startswith("data:"):
        return "sse"
    nonempty = [line.strip() for line in lines if line.strip()]
    if nonempty and all(_is_json_line(line) for line in nonempty):
        return "ndjson"
    return "text"


def _sse_events(lines: list[str]) -> list[Any]:
    events: list[Any] = []
    for line in lines:
        stripped = line.strip()
        if not stripped.startswith("data:"):
            continue
        payload = stripped[len("data:") :]
        if payload.startswith(" "):
            payload = payload[1:]
        payload = payload.strip()
        if not payload or payload == "[DONE]":
            continue
        ok, parsed = _loads(payload)
        events.append(parsed if ok else payload)
    return events


def _ndjson_events(lines: list[str]) -> list[Any]:
    events: list[Any] = []
    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue
        _ok, parsed = _loads(stripped)
        events.append(parsed)
    return events


def _join(prefix: str, key: str) -> str:
    if _IDENT.fullmatch(key):
        return f"{prefix}.{key}"
    escaped = key.replace("\\", "\\\\").replace("'", "\\'")
    return f"{prefix}['{escaped}']"


def _prefer(current: Any, new: Any) -> Any:
    if isinstance(current, dict) and isinstance(new, dict):
        merged = dict(current)
        for key, value in new.items():
            if key in merged:
                merged[key] = _prefer(merged[key], value)
            else:
                merged[key] = value
        return merged
    if isinstance(new, dict) and not isinstance(current, dict):
        return new
    if isinstance(new, list) and not isinstance(current, list):
        return new
    return current


def _walk_dict(data: dict[Any, Any], prefix: str, depth: int, out: list[str]) -> None:
    for key_any, value in data.items():
        key = str(key_any)
        _emit(key, value, _join(prefix, key), depth + 1, out)


def _walk_list(key: str | None, items: list[Any], path: str, depth: int, out: list[str]) -> None:
    if not items:
        out.append(f"{path}[*]")
        return
    if all(isinstance(item, dict) for item in items):
        if key in _CHOICE_KEYS:
            _walk_dict(items[0], f"{path}[0]", depth, out)
            return
        merged: dict[Any, Any] = {}
        for item in items:
            for item_key, item_value in item.items():
                if item_key in merged:
                    merged[item_key] = _prefer(merged[item_key], item_value)
                else:
                    merged[item_key] = item_value
        _walk_dict(merged, f"{path}[*]", depth, out)
        return
    out.append(f"{path}[*]")


def _emit(key: str | None, value: Any, path: str, depth: int, out: list[str]) -> None:
    if depth > _MAX_DEPTH:
        return
    if isinstance(value, dict):
        if not value or depth == _MAX_DEPTH:
            out.append(path)
            return
        _walk_dict(value, path, depth, out)
        return
    if isinstance(value, list):
        if depth == _MAX_DEPTH:
            out.append(path)
            return
        _walk_list(key, value, path, depth, out)
        return
    out.append(path)


def flatten_paths(data: Any) -> list[str]:
    """JSONPaths for a payload, depth-limited to 4.

    Lists of objects collapse to ``[*]``; ``choices``-style arrays use ``[0]``.
    """
    out: list[str] = []
    if isinstance(data, dict):
        _walk_dict(data, "$", 0, out)
    elif isinstance(data, list):
        _walk_list(None, data, "$", 0, out)
    return out


class _SuggestState:
    __slots__ = ("answer", "contexts", "longest")

    def __init__(self) -> None:
        self.answer: tuple[tuple[int, int, int], str] | None = None
        self.longest: tuple[tuple[int, int], str] | None = None
        self.contexts: tuple[tuple[int, int], str, str | None] | None = None


def _consider_answer(state: _SuggestState, key: str, value: str, path: str, depth: int) -> None:
    rank = _ANSWER_RANK.get(key)
    if rank is not None and depth <= _SUGGEST_DEPTH:
        score = (rank, depth, -len(value))
        if state.answer is None or score < state.answer[0]:
            state.answer = (score, path)
    long_score = (-len(value), depth)
    if state.longest is None or long_score < state.longest[0]:
        state.longest = (long_score, path)


def _first_item_key(items: list[dict[str, Any]], keys: tuple[str, ...], *, strings: bool) -> str | None:
    for key in keys:
        for item in items:
            if key not in item or item[key] is None:
                continue
            if strings and not isinstance(item[key], str):
                continue
            if not strings and isinstance(item[key], (dict, list)):
                continue
            return key
    return None


def _context_paths(path: str, items: list[Any]) -> tuple[str | None, str | None]:
    if not items:
        return f"{path}[*]", None
    dicts = [item for item in items if isinstance(item, dict)]
    if dicts and len(dicts) == len(items):
        text_key = _first_item_key(dicts, _TEXT_KEYS, strings=True)
        if text_key is None:
            return None, None
        doc_key = _first_item_key(dicts, _SUGGEST_DOC_KEYS, strings=False)
        doc_path = f"{path}[*].{doc_key}" if doc_key is not None else None
        return f"{path}[*].{text_key}", doc_path
    if all(isinstance(item, str) for item in items):
        return f"{path}[*]", None
    return None, None


def _consider_context(state: _SuggestState, key: str, value: list[Any], path: str, depth: int) -> None:
    rank = _CONTEXT_RANK.get(key)
    if rank is None or depth > _SUGGEST_DEPTH:
        return
    ctx_path, doc_path = _context_paths(path, value)
    if ctx_path is None:
        return
    score = (rank, depth)
    if state.contexts is None or score < state.contexts[0]:
        state.contexts = (score, ctx_path, doc_path)


def _walk_suggest(node: Any, prefix: str, depth: int, state: _SuggestState) -> None:
    if not isinstance(node, dict) or depth >= _MAX_DEPTH:
        return
    for key_any, value in node.items():
        key = str(key_any)
        path = _join(prefix, key)
        child_depth = depth + 1
        if isinstance(value, str):
            _consider_answer(state, key, value, path, child_depth)
        elif isinstance(value, dict):
            _walk_suggest(value, path, child_depth, state)
        elif isinstance(value, list):
            _consider_context(state, key, value, path, child_depth)
            if key in _CHOICE_KEYS and value and isinstance(value[0], dict) and child_depth < _MAX_DEPTH:
                _walk_suggest(value[0], f"{path}[0]", child_depth, state)


def suggest_paths(data: Any) -> dict[str, str | None]:
    """Guess answer, context and doc-id JSONPaths for a sample payload."""
    state = _SuggestState()
    if isinstance(data, dict):
        _walk_suggest(data, "$", 0, state)
    answer = state.answer[1] if state.answer is not None else None
    if answer is None and state.longest is not None:
        answer = state.longest[1]
    if state.contexts is None:
        return {"answer_path": answer, "contexts_path": None, "doc_ids_path": None}
    return {
        "answer_path": answer,
        "contexts_path": state.contexts[1],
        "doc_ids_path": state.contexts[2],
    }


async def _read_body(resp: httpx.Response, *, track_chunk: bool) -> tuple[bytes, float | None]:
    if not track_chunk:
        return await resp.aread(), None
    parts: list[bytes] = []
    first: float | None = None
    async for chunk in resp.aiter_bytes():
        if chunk and first is None:
            first = time.perf_counter()
        if chunk:
            parts.append(chunk)
    return b"".join(parts), first


class HttpAdapter:
    """Call an HTTP target. Transport and status failures become ``Response.error``."""

    def __init__(
        self,
        target: HttpTarget,
        *,
        env: Mapping[str, str] | None = None,
        client: httpx.AsyncClient | None = None,
        base_delay: float = 0.5,
    ) -> None:
        self.target = target
        self._env = env
        self._client = client
        self._owns_client = client is None
        self.base_delay = base_delay
        self._semaphore = asyncio.Semaphore(target.concurrency)

    def _ensure_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=None)
            self._owns_client = True
        return self._client

    def _backoff(self, attempt: int, retry_after: str | None) -> float:
        delay = _retry_after_delay(retry_after)
        if delay is None:
            delay = self.base_delay * (2**attempt)
        if delay < 0:
            delay = 0.0
        return min(delay, _RETRY_AFTER_CAP_S)

    async def call(self, case: Case) -> Response:
        async with self._semaphore:
            return await self._call(case)

    async def _call(self, case: Case) -> Response:
        url, headers = resolve_outbound(
            self.target.url,
            self.target.headers,
            allowed_env=self.target.allowed_env,
            allowed_hosts=self.target.allowed_hosts,
            env=self._env,
        )
        client = self._ensure_client()
        total = max(self.target.retries, 0) + 1
        last = Response(error="request failed", attempts=total)
        for attempt in range(total):
            prepared = _prepare_request(
                self.target.method,
                self.target.body_template,
                case.input,
                case.vars,
                case.model_dump(),
                headers,
                self.target.timeout_s,
            )
            start = time.perf_counter()
            try:
                response, retry_after, retryable = await self._exchange(
                    client, url, prepared, start, attempt + 1
                )
            except httpx.TimeoutException:
                last = Response(
                    error=f"timeout after {self.target.timeout_s}s",
                    attempts=attempt + 1,
                    latency_ms=_elapsed_ms(start),
                )
            except httpx.TransportError as exc:
                last = Response(
                    error=f"connection error: {exc}",
                    attempts=attempt + 1,
                    latency_ms=_elapsed_ms(start),
                )
            else:
                if retryable and attempt + 1 < total:
                    await asyncio.sleep(self._backoff(attempt, retry_after))
                    last = response
                    continue
                return response
            if attempt + 1 < total:
                await asyncio.sleep(self._backoff(attempt, None))
        return last

    async def _exchange(
        self,
        client: httpx.AsyncClient,
        url: str,
        prepared: _Prepared,
        start: float,
        attempts: int,
    ) -> tuple[Response, str | None, bool]:
        async with client.stream(
            prepared.method,
            url,
            headers=prepared.headers,
            params=prepared.params,
            json=prepared.json_body if prepared.send_json else None,
            content=None if prepared.send_json else prepared.content,
            timeout=prepared.timeout,
        ) as resp:
            header_at = time.perf_counter()
            retryable = _retryable_status(resp.status_code)
            track_chunk = self.target.stream and not retryable and resp.status_code < 400
            body, first_chunk = await _read_body(resp, track_chunk=track_chunk)
            end = time.perf_counter()
            ttfb_at = header_at
            if self.target.stream and first_chunk is not None:
                ttfb_at = first_chunk
            response = self._response_from_body(
                resp.status_code,
                resp.headers.get("content-type", ""),
                body,
                latency_ms=(end - start) * 1000.0,
                ttfb_ms=(ttfb_at - start) * 1000.0,
                attempts=attempts,
            )
            retry_after = resp.headers.get("Retry-After") if retryable else None
            return response, retry_after, retryable

    def _response_from_body(
        self,
        status: int,
        content_type: str,
        body: bytes,
        *,
        latency_ms: float,
        ttfb_ms: float,
        attempts: int,
    ) -> Response:
        common = {
            "status_code": status,
            "latency_ms": latency_ms,
            "ttfb_ms": ttfb_ms,
            "attempts": attempts,
        }
        if status >= 400:
            return Response(error=_http_error(status, body), raw=_raw_document(body), **common)
        text = _decode(body)
        if self.target.stream:
            return self._from_stream(text, content_type, common)
        return self._from_document(text, common)

    def _from_document(self, text: str, common: dict[str, Any]) -> Response:
        ok, data = _loads(text)
        if not ok:
            if self.target.answer_path == "$":
                return Response(answer=text, raw=text[:_RAW_TEXT_LIMIT], **common)
            return Response(
                error=f"response is not JSON (answer_path {self.target.answer_path})",
                raw=text[:_RAW_TEXT_LIMIT],
                **common,
            )
        answer, err = _first_answer(data, self.target.answer_path)
        contexts = _assemble_contexts(data, self.target.contexts_path, self.target.doc_ids_path)
        if err:
            return Response(error=err, contexts=contexts, raw=data, **common)
        return Response(answer=answer, contexts=contexts, raw=data, **common)

    def _from_stream(self, text: str, content_type: str, common: dict[str, Any]) -> Response:
        lines = text.splitlines()
        kind = _stream_kind(content_type, lines)
        if kind == "text":
            return Response(answer=text, raw=text[:_RAW_TEXT_LIMIT], **common)
        events = _sse_events(lines) if kind == "sse" else _ndjson_events(lines)
        parts: list[str] = []
        ctx_event: Any = None
        ctx_hit = False
        ids_event: Any = None
        ids_hit = False
        for event in events:
            if isinstance(event, str):
                parts.append(event)
                continue
            if not isinstance(event, (dict, list)):
                if event is not None:
                    parts.append(json.dumps(event))
                continue
            piece = _stream_piece(event, self.target.answer_path)
            if piece is not None:
                parts.append(piece)
            if self.target.contexts_path and _matches(event, self.target.contexts_path):
                ctx_event = event
                ctx_hit = True
            if self.target.doc_ids_path and _matches(event, self.target.doc_ids_path):
                ids_event = event
                ids_hit = True
        contexts = self._stream_contexts(
            ctx_event if ctx_hit else None,
            ids_event if ids_hit else None,
        )
        return Response(answer="".join(parts), contexts=contexts, raw=events[:_RAW_EVENT_LIMIT], **common)

    def _stream_contexts(self, ctx_event: Any | None, ids_event: Any | None) -> list[Context] | None:
        contexts_path = self.target.contexts_path
        doc_ids_path = self.target.doc_ids_path
        if contexts_path is None and doc_ids_path is None:
            return None
        contexts: list[Context] | None = None
        if contexts_path is not None:
            if ctx_event is None:
                contexts = []
            else:
                contexts = [
                    _to_context(value)
                    for value in _flat_values(ctx_event, contexts_path)
                    if value is not None
                ]
        if doc_ids_path is None:
            return contexts
        ids = _flat_values(ids_event, doc_ids_path) if ids_event is not None else []
        if ids:
            return _assign_ids(contexts, ids)
        return contexts if contexts is not None else []

    async def aclose(self) -> None:
        if self._owns_client and self._client is not None:
            await self._client.aclose()
            self._client = None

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
        return f"{self.target.method} {self.target.url}"


def _probe_from_response(status: int, body: bytes, latency_ms: float) -> ProbeResult:
    text = _decode(body)
    ok, parsed = _loads(text)
    error = _http_error(status, body) if status >= 400 else None
    if ok and isinstance(parsed, (dict, list)):
        return ProbeResult(
            status_code=status,
            latency_ms=latency_ms,
            raw=parsed,
            keys=flatten_paths(parsed),
            suggestion=suggest_paths(parsed),
            error=error,
        )
    return ProbeResult(
        status_code=status,
        latency_ms=latency_ms,
        raw=parsed if ok else text[:_RAW_TEXT_LIMIT],
        keys=[],
        suggestion=_blank_suggestion(),
        error=error,
    )


async def probe_endpoint(
    url: str,
    *,
    headers: dict[str, str] | None = None,
    body_template: str = '{"question": "{{input}}"}',
    sample_input: str = "What can you help me with?",
    method: str = "POST",
    timeout: float = 30.0,
    client: httpx.AsyncClient | None = None,
    allowed_env: list[str] | None = None,
    allowed_hosts: list[str] | None = None,
) -> ProbeResult:
    """Send one sample request and suggest JSONPaths. HTTP failures are returned, not raised.

    ``url`` and header values are env-interpolated (``${VAR}`` / ``${VAR:-default}``).
    A missing variable still raises ``MissingEnvError``. Credential names and hosts outside
    the allowlist raise ``EnvNotAllowedError`` / ``HostNotAllowedError``.
    """
    resolved_url, resolved_headers = resolve_outbound(
        url,
        headers or {},
        allowed_env=list(allowed_env or []),
        allowed_hosts=list(allowed_hosts or []),
    )
    owns_client = client is None
    http = client if client is not None else httpx.AsyncClient(timeout=None)
    start = time.perf_counter()
    try:
        prepared = _prepare_request(method, body_template, sample_input, {}, {}, resolved_headers, timeout)
        try:
            response = await http.request(
                prepared.method,
                resolved_url,
                headers=prepared.headers,
                params=prepared.params,
                json=prepared.json_body if prepared.send_json else None,
                content=None if prepared.send_json else prepared.content,
                timeout=prepared.timeout,
            )
        except httpx.TimeoutException:
            return ProbeResult(latency_ms=_elapsed_ms(start), error=f"timeout after {timeout}s")
        except httpx.TransportError as exc:
            return ProbeResult(latency_ms=_elapsed_ms(start), error=f"connection error: {exc}")
        return _probe_from_response(response.status_code, response.content, _elapsed_ms(start))
    finally:
        if owns_client:
            await http.aclose()
