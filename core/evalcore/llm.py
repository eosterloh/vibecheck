"""Thin LiteLLM wrapper: model resolution, JSON calls, cost tracking and cassettes.

Cassettes make LLM-dependent code testable without keys: set EVALCORE_CASSETTE=<file.json> and
EVALCORE_CASSETTE_MODE=record|replay. Replay never touches the network.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

OFFLINE = "offline"

# Cheap flash-lite/mini-class judges by default; `strict` picks a larger model from the same provider.
_PROVIDER_DEFAULTS: list[tuple[str, str, str]] = [
    ("OPENAI_API_KEY", "openai/gpt-4.1-mini", "openai/gpt-4.1"),
    ("GEMINI_API_KEY", "gemini/gemini-2.5-flash-lite", "gemini/gemini-2.5-pro"),
    ("ANTHROPIC_API_KEY", "anthropic/claude-3-5-haiku-latest", "anthropic/claude-sonnet-4-5"),
    ("OPENROUTER_API_KEY", "openrouter/google/gemini-2.5-flash-lite", "openrouter/openai/gpt-4.1"),
]


class LLMError(Exception):
    pass


class LLMUnavailableError(LLMError):
    """No credentials / cassette entry: callers should fall back (offline judge, replay, stats gate)."""


@dataclass
class LLMResult:
    text: str
    model: str
    cost_usd: float = 0.0
    cached: bool = False


def resolve_model(name: str | None) -> str:
    """Map `default` / `strict` / explicit names to a concrete model, or `offline` when no key exists."""
    name = (name or "default").strip()
    if name == OFFLINE:
        return OFFLINE
    env_override = os.environ.get("EVALCORE_JUDGE_MODEL")
    if name in ("default", "strict"):
        if env_override:
            return env_override
        if _cassette_mode() == "replay":
            return "cassette/default"
        for key, cheap, strict in _PROVIDER_DEFAULTS:
            if os.environ.get(key):
                return strict if name == "strict" else cheap
        return OFFLINE
    return name


def has_credentials(model: str) -> bool:
    if model == OFFLINE:
        return False
    if _cassette_mode() == "replay":
        return True
    try:
        import litellm

        info = litellm.validate_environment(model=model)
        return bool(info.get("keys_in_environment"))
    except Exception:
        return False


# ---------------------------------------------------------------- cassettes


_cassette_lock = threading.Lock()
_cassette_cache: dict[str, dict[str, Any]] = {}


def _cassette_mode() -> str | None:
    if not os.environ.get("EVALCORE_CASSETTE"):
        return None
    return os.environ.get("EVALCORE_CASSETTE_MODE", "replay")


def request_key(model: str, messages: list[dict[str, str]], params: dict[str, Any]) -> str:
    payload = json.dumps({"messages": messages, "params": params}, sort_keys=True)
    return hashlib.sha256(payload.encode()).hexdigest()[:24]


def _load_cassette(path: str) -> dict[str, Any]:
    with _cassette_lock:
        if path not in _cassette_cache:
            p = Path(path)
            _cassette_cache[path] = json.loads(p.read_text()) if p.exists() else {}
        return _cassette_cache[path]


def _save_cassette(path: str) -> None:
    with _cassette_lock:
        Path(path).write_text(json.dumps(_cassette_cache[path], indent=2, sort_keys=True))


# ---------------------------------------------------------------- calls


async def complete(
    model: str,
    messages: list[dict[str, str]],
    *,
    temperature: float | None = 0.0,
    json_mode: bool = False,
    max_tokens: int | None = None,
    timeout: float = 60.0,
    retries: int = 2,
    extra: dict[str, Any] | None = None,
) -> LLMResult:
    params: dict[str, Any] = {"temperature": temperature, "json": json_mode, "max_tokens": max_tokens}
    if extra:
        params.update(extra)
    mode = _cassette_mode()
    key = request_key(model, messages, params)
    if mode == "replay":
        tape = _load_cassette(os.environ["EVALCORE_CASSETTE"])
        if key not in tape:
            raise LLMUnavailableError(f"cassette miss for request {key}")
        return LLMResult(text=tape[key]["text"], model=tape[key].get("model", model), cached=True)
    if model == OFFLINE or not has_credentials(model):
        raise LLMUnavailableError(f"no credentials for model {model!r}")

    import litellm

    kwargs: dict[str, Any] = {"model": model, "messages": messages, "timeout": timeout}
    if temperature is not None:
        kwargs["temperature"] = temperature
    if max_tokens:
        kwargs["max_tokens"] = max_tokens
    if json_mode:
        kwargs["response_format"] = {"type": "json_object"}
    if extra:
        kwargs.update(extra)
    last: Exception | None = None
    for attempt in range(retries + 1):
        try:
            resp = await litellm.acompletion(**kwargs)
            text = resp.choices[0].message.content or ""
            try:
                cost = float(litellm.completion_cost(completion_response=resp) or 0.0)
            except Exception:
                cost = 0.0
            if mode == "record":
                tape = _load_cassette(os.environ["EVALCORE_CASSETTE"])
                tape[key] = {"model": model, "text": text}
                _save_cassette(os.environ["EVALCORE_CASSETTE"])
            return LLMResult(text=text, model=model, cost_usd=cost)
        except Exception as e:
            last = e
            if "auth" in type(e).__name__.lower() or "api key" in str(e).lower():
                raise LLMUnavailableError(str(e)) from e
            await asyncio.sleep(min(2**attempt, 8))
    raise LLMError(f"{model}: {last}")


async def complete_json(
    model: str, messages: list[dict[str, str]], **kw: Any
) -> tuple[dict[str, Any], LLMResult]:
    res = await complete(model, messages, json_mode=True, **kw)
    return parse_json(res.text), res


def parse_json(text: str) -> dict[str, Any]:
    text = text.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if fence:
        text = fence.group(1).strip()
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", text, re.S)
        if not m:
            raise LLMError(f"model did not return JSON: {text[:200]}") from None
        data = json.loads(m.group(0))
    if not isinstance(data, dict):
        raise LLMError("expected a JSON object")
    return data


async def embed(model: str, texts: list[str]) -> list[list[float]]:
    if model == OFFLINE or not has_credentials(model):
        raise LLMUnavailableError(f"no credentials for embedding model {model!r}")
    import litellm

    resp = await litellm.aembedding(model=model, input=texts)
    return [d["embedding"] for d in resp.data]


def embedding_model() -> str:
    if os.environ.get("EVALCORE_EMBED_MODEL"):
        return os.environ["EVALCORE_EMBED_MODEL"]
    if os.environ.get("OPENAI_API_KEY"):
        return "openai/text-embedding-3-small"
    if os.environ.get("GEMINI_API_KEY"):
        return "gemini/text-embedding-004"
    return OFFLINE
