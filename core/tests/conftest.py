from __future__ import annotations

import os
from pathlib import Path

import pytest

FIXTURES = Path(__file__).parent / "fixtures"
GOLDEN = Path(__file__).parent / "golden"


@pytest.fixture(autouse=True)
def _offline_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Tests never see real keys unless explicitly running the `live` marker."""
    if os.environ.get("EVALCORE_LIVE") != "1":
        for key in (
            "OPENAI_API_KEY",
            "GEMINI_API_KEY",
            "ANTHROPIC_API_KEY",
            "OPENROUTER_API_KEY",
            "EVALCORE_JUDGE_MODEL",
        ):
            monkeypatch.delenv(key, raising=False)
    monkeypatch.delenv("EVALCORE_CASSETTE", raising=False)
    monkeypatch.delenv("EVALCORE_CASSETTE_MODE", raising=False)
