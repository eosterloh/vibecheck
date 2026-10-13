"""Disk cache for judge scores, keyed by (judge, prompt version/hash, model, input, answer, contexts).

Unchanged answers are never re-judged, which is what makes PR runs cheap: most cases do not change.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
from pathlib import Path
from typing import Any

from .models import Score

DEFAULT_CACHE_DIR = Path(".evals/.cache")


def cache_key(**parts: Any) -> str:
    return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()


class JudgeCache:
    def __init__(self, path: str | Path | None = None) -> None:
        p = Path(path) if path else DEFAULT_CACHE_DIR / "judge.sqlite"
        p.parent.mkdir(parents=True, exist_ok=True)
        self.path = p
        self._lock = threading.Lock()
        self._db = sqlite3.connect(p, check_same_thread=False)
        self._db.execute("CREATE TABLE IF NOT EXISTS scores (key TEXT PRIMARY KEY, score TEXT NOT NULL)")
        self._db.commit()
        self.hits = 0
        self.misses = 0

    def get(self, key: str) -> Score | None:
        with self._lock:
            row = self._db.execute("SELECT score FROM scores WHERE key = ?", (key,)).fetchone()
        if row is None:
            self.misses += 1
            return None
        self.hits += 1
        score = Score.model_validate_json(row[0])
        return score.model_copy(update={"cached": True, "cost_usd": 0.0})

    def put(self, key: str, score: Score) -> None:
        with self._lock:
            self._db.execute(
                "INSERT OR REPLACE INTO scores (key, score) VALUES (?, ?)", (key, score.model_dump_json())
            )
            self._db.commit()

    def close(self) -> None:
        with self._lock:
            self._db.close()


class JsonCache:
    """Tiny file-per-key cache (used for gate decisions)."""

    def __init__(self, directory: str | Path) -> None:
        self.dir = Path(directory)

    def get(self, key: str) -> dict[str, Any] | None:
        p = self.dir / f"{key}.json"
        if not p.exists():
            return None
        try:
            data = json.loads(p.read_text())
        except json.JSONDecodeError:
            return None
        return data if isinstance(data, dict) else None

    def put(self, key: str, value: dict[str, Any]) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        (self.dir / f"{key}.json").write_text(json.dumps(value, indent=2))
