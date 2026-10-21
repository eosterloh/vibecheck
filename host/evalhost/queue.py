"""SQLite job queue. A newer commit for the same pull request cancels the one still waiting."""

from __future__ import annotations

import json
import sqlite3
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass
class Job:
    id: int
    kind: str
    payload: dict[str, Any]
    status: str
    key: str


class JobQueue:
    def __init__(self, path: Path) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS jobs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    kind TEXT NOT NULL,
                    payload TEXT NOT NULL,
                    status TEXT NOT NULL,
                    key TEXT NOT NULL,
                    error TEXT,
                    created_at TEXT DEFAULT CURRENT_TIMESTAMP
                )
                """
            )

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def enqueue(self, kind: str, payload: dict[str, Any]) -> Job:
        key = _key(kind, payload)
        with self._lock, self._connect() as conn:
            existing = conn.execute(
                "SELECT id, kind, payload, status, key FROM jobs WHERE key = ? AND status IN ('queued', 'running')",
                (key,),
            ).fetchone()
            if existing:
                return _row(existing)
            repo, pr, sha = payload.get("repo"), payload.get("pr"), payload.get("head_sha")
            if repo and pr and sha:
                conn.execute(
                    """
                    UPDATE jobs SET status = 'cancelled', error = 'superseded'
                    WHERE status = 'queued' AND json_extract(payload, '$.repo') = ?
                      AND json_extract(payload, '$.pr') = ?
                      AND json_extract(payload, '$.head_sha') != ?
                    """,
                    (repo, pr, sha),
                )
            cur = conn.execute(
                "INSERT INTO jobs (kind, payload, status, key) VALUES (?, ?, 'queued', ?)",
                (kind, json.dumps(payload), key),
            )
            row_id = cur.lastrowid
            if row_id is None:
                raise RuntimeError("job insert did not return an id")
            job_id = int(row_id)
            row = conn.execute(
                "SELECT id, kind, payload, status, key FROM jobs WHERE id = ?", (job_id,)
            ).fetchone()
            assert row is not None
            return _row(row)

    def claim(self) -> Job | None:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT id, kind, payload, status, key FROM jobs WHERE status = 'queued' ORDER BY id LIMIT 1"
            ).fetchone()
            if row is None:
                return None
            conn.execute("UPDATE jobs SET status = 'running' WHERE id = ?", (row["id"],))
            return Job(
                int(row["id"]), str(row["kind"]), json.loads(row["payload"]), "running", str(row["key"])
            )

    def finish(self, job_id: int) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("UPDATE jobs SET status = 'done' WHERE id = ?", (job_id,))

    def fail(self, job_id: int, error: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("UPDATE jobs SET status = 'error', error = ? WHERE id = ?", (error[:500], job_id))

    def status(self, job_id: int) -> str:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT status FROM jobs WHERE id = ?", (job_id,)).fetchone()
            return str(row["status"]) if row else "missing"

    def counts(self) -> dict[str, int]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT status, COUNT(*) AS n FROM jobs GROUP BY status").fetchall()
            return {str(row["status"]): int(row["n"]) for row in rows}


def _key(kind: str, payload: dict[str, Any]) -> str:
    return f"{kind}:{payload.get('repo')}:{payload.get('pr')}:{payload.get('head_sha')}:{payload.get('ref')}"


def _row(row: sqlite3.Row) -> Job:
    return Job(
        int(row["id"]), str(row["kind"]), json.loads(row["payload"]), str(row["status"]), str(row["key"])
    )
