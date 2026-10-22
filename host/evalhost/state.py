"""Run history and the 'blocked on you' inbox. SQLite, same file the dashboard can read locally."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path


@dataclass
class RunRecord:
    id: int
    repo: str
    pr: int | None
    sha: str
    verdict: str
    infra: bool
    summary: str
    scorecard: str
    detail: str = ""


@dataclass
class SetupEvent:
    id: int
    repo: str
    message: str


@dataclass
class OrgUsage:
    repo: str
    plan: str
    pr_runs: int
    spend_usd: float


@dataclass
class BlockedItem:
    id: int
    repo: str
    pr: int | None
    reason: str
    ask: str
    resolved: bool


class State:
    def __init__(self, path: Path) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS runs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    repo TEXT NOT NULL,
                    pr INTEGER,
                    sha TEXT NOT NULL,
                    verdict TEXT NOT NULL,
                    infra INTEGER NOT NULL,
                    summary TEXT NOT NULL,
                    scorecard TEXT NOT NULL,
                    detail TEXT NOT NULL DEFAULT '',
                    created_at TEXT DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS setup_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    repo TEXT NOT NULL,
                    message TEXT NOT NULL,
                    created_at TEXT DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS latest_runs (
                    repo TEXT NOT NULL,
                    pr INTEGER NOT NULL,
                    payload TEXT NOT NULL,
                    PRIMARY KEY (repo, pr)
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS orgs (
                    repo TEXT PRIMARY KEY,
                    plan TEXT NOT NULL DEFAULT 'free',
                    pr_runs INTEGER NOT NULL DEFAULT 0,
                    spend_usd REAL NOT NULL DEFAULT 0
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS blocked (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    repo TEXT NOT NULL,
                    pr INTEGER,
                    reason TEXT NOT NULL,
                    ask TEXT NOT NULL,
                    resolved INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT DEFAULT CURRENT_TIMESTAMP
                )
                """
            )

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        return conn

    def add_run(
        self,
        repo: str,
        pr: int | None,
        sha: str,
        verdict: str,
        infra: bool,
        summary: str,
        scorecard: str,
        detail: str = "",
    ) -> int:
        with self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO runs (repo, pr, sha, verdict, infra, summary, scorecard, detail) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (repo, pr, sha, verdict, int(infra), summary, scorecard, detail),
            )
            row_id = cur.lastrowid
            if row_id is None:
                raise RuntimeError("run insert did not return an id")
            return int(row_id)

    def runs(self, repo: str | None = None) -> list[RunRecord]:
        with self._connect() as conn:
            if repo:
                rows = conn.execute("SELECT * FROM runs WHERE repo = ? ORDER BY id DESC", (repo,)).fetchall()
            else:
                rows = conn.execute("SELECT * FROM runs ORDER BY id DESC").fetchall()
        return [_run(row) for row in rows]

    def run(self, run_id: int) -> RunRecord | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
        return _run(row) if row else None

    def add_blocked(self, repo: str, pr: int | None, reason: str, ask: str) -> int:
        with self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO blocked (repo, pr, reason, ask) VALUES (?, ?, ?, ?)",
                (repo, pr, reason, ask),
            )
            row_id = cur.lastrowid
            if row_id is None:
                raise RuntimeError("blocked insert did not return an id")
            return int(row_id)

    def resolve_blocked(self, repo: str) -> None:
        with self._connect() as conn:
            conn.execute("UPDATE blocked SET resolved = 1 WHERE repo = ? AND resolved = 0", (repo,))

    def inbox(self, *, include_resolved: bool = False) -> list[BlockedItem]:
        query = "SELECT * FROM blocked" if include_resolved else "SELECT * FROM blocked WHERE resolved = 0"
        with self._connect() as conn:
            rows = conn.execute(query + " ORDER BY id DESC").fetchall()
        return [
            BlockedItem(
                id=int(row["id"]),
                repo=str(row["repo"]),
                pr=row["pr"],
                reason=str(row["reason"]),
                ask=str(row["ask"]),
                resolved=bool(row["resolved"]),
            )
            for row in rows
        ]

    def usage(self, repo: str) -> OrgUsage:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM orgs WHERE repo = ?", (repo,)).fetchone()
        if row is None:
            return OrgUsage(repo=repo, plan="free", pr_runs=0, spend_usd=0.0)
        return OrgUsage(
            repo=repo,
            plan=str(row["plan"]),
            pr_runs=int(row["pr_runs"]),
            spend_usd=float(row["spend_usd"]),
        )

    def set_usage(self, repo: str, *, plan: str, pr_runs: int, spend_usd: float) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO orgs (repo, plan, pr_runs, spend_usd) VALUES (?, ?, ?, ?)
                ON CONFLICT(repo) DO UPDATE SET plan = excluded.plan, pr_runs = excluded.pr_runs,
                    spend_usd = excluded.spend_usd
                """,
                (repo, plan, pr_runs, spend_usd),
            )

    def add_event(self, repo: str, message: str) -> None:
        with self._connect() as conn:
            conn.execute("INSERT INTO setup_events (repo, message) VALUES (?, ?)", (repo, message))

    def events(self, repo: str | None = None) -> list[SetupEvent]:
        with self._connect() as conn:
            if repo:
                rows = conn.execute(
                    "SELECT id, repo, message FROM setup_events WHERE repo = ? ORDER BY id", (repo,)
                ).fetchall()
            else:
                rows = conn.execute("SELECT id, repo, message FROM setup_events ORDER BY id").fetchall()
        return [SetupEvent(int(row["id"]), str(row["repo"]), str(row["message"])) for row in rows]

    def save_latest_run(self, repo: str, pr: int, payload: str) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO latest_runs (repo, pr, payload) VALUES (?, ?, ?)
                ON CONFLICT(repo, pr) DO UPDATE SET payload = excluded.payload
                """,
                (repo, pr, payload),
            )

    def latest_run_payload(self, repo: str, pr: int) -> str | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT payload FROM latest_runs WHERE repo = ? AND pr = ?", (repo, pr)
            ).fetchone()
        return str(row["payload"]) if row else None

    def record_usage(self, repo: str, cost_usd: float) -> None:
        current = self.usage(repo)
        self.set_usage(
            repo,
            plan=current.plan,
            pr_runs=current.pr_runs + 1,
            spend_usd=current.spend_usd + cost_usd,
        )


def _run(row: sqlite3.Row) -> RunRecord:
    return RunRecord(
        id=int(row["id"]),
        repo=str(row["repo"]),
        pr=row["pr"],
        sha=str(row["sha"]),
        verdict=str(row["verdict"]),
        infra=bool(row["infra"]),
        summary=str(row["summary"]),
        scorecard=str(row["scorecard"]),
        detail=str(row["detail"] or ""),
    )
