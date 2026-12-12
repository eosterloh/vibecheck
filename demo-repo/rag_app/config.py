"""Runtime settings for the Parcelpath docs assistant."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from rag_app.defaults import (
    DEFAULT_MODEL,
    DEFAULT_NOISE,
    DEFAULT_NOOP,
    DEFAULT_PROMPT,
    DEFAULT_SLEEP_MS,
    DEFAULT_TOP_K,
)

_TRUE = {"1", "true", "yes", "on"}


def default_docs_dir() -> Path:
    return Path(__file__).resolve().parent.parent / "docs"


def _raw(name: str) -> str | None:
    value = os.environ.get(name)
    if value is None or value.strip() == "":
        return None
    return value.strip()


def _env_int(name: str, default: int) -> int:
    raw = _raw(name)
    return default if raw is None else int(raw)


def _env_float(name: str, default: float) -> float:
    raw = _raw(name)
    return default if raw is None else float(raw)


def _env_bool(name: str, default: bool) -> bool:
    raw = _raw(name)
    if raw is None:
        return default
    return raw.lower() in _TRUE


def _env_str(name: str, default: str) -> str:
    raw = _raw(name)
    return default if raw is None else raw


@dataclass(frozen=True)
class Settings:
    top_k: int = DEFAULT_TOP_K
    prompt: str = DEFAULT_PROMPT
    model: str = DEFAULT_MODEL
    sleep_ms: float = DEFAULT_SLEEP_MS
    noop: bool = DEFAULT_NOOP
    noise: float = DEFAULT_NOISE
    base_latency_ms: str = "20-60"
    docs_dir: Path = field(default_factory=default_docs_dir)
    seed: int | None = None
    answer_backend: str = "offline"

    @classmethod
    def from_env(cls) -> Settings:
        docs = _raw("DOCS_DIR")
        return cls(
            top_k=_env_int("TOP_K", DEFAULT_TOP_K),
            prompt=_env_str("PROMPT", DEFAULT_PROMPT),
            model=_env_str("MODEL", DEFAULT_MODEL),
            sleep_ms=_env_float("SLEEP_MS", DEFAULT_SLEEP_MS),
            noop=_env_bool("NOOP", DEFAULT_NOOP),
            noise=_env_float("NOISE", DEFAULT_NOISE),
            base_latency_ms=_env_str("BASE_LATENCY_MS", "20-60"),
            docs_dir=Path(docs) if docs is not None else default_docs_dir(),
            seed=_env_int("SEED", 0) if _raw("SEED") is not None else None,
            answer_backend=_env_str("ANSWER_BACKEND", "offline"),
        )

    def variant(self) -> dict[str, object]:
        return {
            "top_k": self.top_k,
            "prompt": self.prompt,
            "model": self.model,
            "sleep_ms": self.sleep_ms,
            "noop": self.noop,
            "noise": self.noise,
            "base_latency_ms": self.base_latency_ms,
            "seed": self.seed,
            "answer_backend": self.answer_backend,
        }

    def latency_bounds_ms(self) -> tuple[float, float]:
        left, right = self.base_latency_ms.split("-", 1)
        lo, hi = float(left), float(right)
        if hi < lo:
            lo, hi = hi, lo
        return lo, hi
