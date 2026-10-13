"""Adapters that call the system under test."""

from __future__ import annotations

from collections.abc import Mapping

from ..models import HttpTarget, ModelPromptTarget
from .base import Adapter
from .http import (
    HttpAdapter,
    ProbeResult,
    flatten_paths,
    probe_endpoint,
    suggest_paths,
)
from .model_prompt import ModelPromptAdapter

__all__ = [
    "HttpAdapter",
    "ModelPromptAdapter",
    "ProbeResult",
    "flatten_paths",
    "make_adapter",
    "probe_endpoint",
    "suggest_paths",
]


def make_adapter(
    target: HttpTarget | ModelPromptTarget,
    *,
    env: Mapping[str, str] | None = None,
) -> Adapter:
    """Build the adapter for a suite target."""
    if isinstance(target, HttpTarget):
        return HttpAdapter(target, env=env)
    if isinstance(target, ModelPromptTarget):
        return ModelPromptAdapter(target)
    raise TypeError(f"unsupported target: {type(target).__name__}")
