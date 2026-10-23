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


@dataclass
class IngestTokenRecord:
    repo: str
    prefix: str
    token_hash: str
    created_at: str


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
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS installations (
                    repo TEXT PRIMARY KEY,
                    installation_id INTEGER NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS ingest_tokens (
                    token_hash TEXT PRIMARY KEY,
                    repo TEXT NOT NULL,
                    prefix TEXT NOT NULL,
                    created_at TEXT DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS external_baselines (
                    repo TEXT NOT NULL,
                    suite TEXT NOT NULL,
                    base_ref TEXT NOT NULL,
                    run_id TEXT NOT NULL,
                    sha TEXT NOT NULL,
                    payload TEXT NOT NULL,
                    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (repo, suite, base_ref, run_id)
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS ingest_receipts (
                    repo TEXT NOT NULL,
                    pr INTEGER NOT NULL,
                    run_id TEXT NOT NULL,
                    PRIMARY KEY (repo, pr, run_id)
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

    def set_installation(self, repo: str, installation_id: int) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO installations (repo, installation_id) VALUES (?, ?)
                ON CONFLICT(repo) DO UPDATE SET installation_id = excluded.installation_id
                """,
                (repo, installation_id),
            )

    def installation_id(self, repo: str) -> int | None:
        with self._connect() as conn:
            row = conn.execute("SELECT installation_id FROM installations WHERE repo = ?", (repo,)).fetchone()
        return int(row["installation_id"]) if row else None

    def insert_ingest_token(self, repo: str, token_hash: str, prefix: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO ingest_tokens (token_hash, repo, prefix) VALUES (?, ?, ?)",
                (token_hash, repo, prefix),
            )

    def find_ingest_token(self, token_hash: str) -> tuple[str, str] | None:
        """Return ``(stored_hash, repo)`` for a SHA-256 hex digest. The plaintext is not stored."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT token_hash, repo FROM ingest_tokens WHERE token_hash = ?",
                (token_hash,),
            ).fetchone()
        if row is None:
            return None
        return str(row["token_hash"]), str(row["repo"])

    def ingest_tokens(self) -> list[IngestTokenRecord]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT repo, prefix, token_hash, created_at FROM ingest_tokens ORDER BY created_at, prefix"
            ).fetchall()
        return [
            IngestTokenRecord(
                repo=str(row["repo"]),
                prefix=str(row["prefix"]),
                token_hash=str(row["token_hash"]),
                created_at=str(row["created_at"] or ""),
            )
            for row in rows
        ]

    def revoke_ingest_prefix(self, prefix: str) -> int:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM ingest_tokens WHERE prefix = ?", (prefix,))
            return int(cur.rowcount)

    def save_external_baseline(
        self,
        repo: str,
        suite: str,
        base_ref: str,
        run_id: str,
        sha: str,
        payload: str,
        *,
        keep: int,
    ) -> int:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO external_baselines (repo, suite, base_ref, run_id, sha, payload)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(repo, suite, base_ref, run_id)
                DO UPDATE SET sha = excluded.sha, payload = excluded.payload, created_at = CURRENT_TIMESTAMP
                """,
                (repo, suite, base_ref, run_id, sha, payload),
            )
            conn.execute(
                """
                DELETE FROM external_baselines
                WHERE repo = ? AND suite = ? AND base_ref = ? AND run_id NOT IN (
                    SELECT run_id FROM external_baselines
                    WHERE repo = ? AND suite = ? AND base_ref = ?
                    ORDER BY created_at DESC, rowid DESC
                    LIMIT ?
                )
                """,
                (repo, suite, base_ref, repo, suite, base_ref, keep),
            )
            row = conn.execute(
                """
                SELECT COUNT(*) AS n FROM external_baselines
                WHERE repo = ? AND suite = ? AND base_ref = ?
                """,
                (repo, suite, base_ref),
            ).fetchone()
        return int(row["n"]) if row else 0

    def external_baseline_payloads(self, repo: str, suite: str, base_ref: str) -> list[str]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT payload FROM external_baselines
                WHERE repo = ? AND suite = ? AND base_ref = ?
                ORDER BY created_at ASC, rowid ASC
                """,
                (repo, suite, base_ref),
            ).fetchall()
        return [str(row["payload"]) for row in rows]

    def claim_ingest(self, repo: str, pr: int, run_id: str) -> bool:
        """True the first time this pull-request run is counted against the plan."""
        with self._connect() as conn:
            cur = conn.execute(
                "INSERT OR IGNORE INTO ingest_receipts (repo, pr, run_id) VALUES (?, ?, ?)",
                (repo, pr, run_id),
            )
            return cur.rowcount == 1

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
