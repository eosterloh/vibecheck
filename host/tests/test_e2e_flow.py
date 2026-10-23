"""Fresh repo → setup PR → regressing PR gets a failing check. No GitHub credentials."""

from __future__ import annotations

import socket
import threading
import time
from pathlib import Path

import httpx
import uvicorn

from evalhost.config import Settings
from evalhost.github import MemoryGitHub, SingleHub
from evalhost.messages import BLOCKED_MARKER, SCORECARD_MARKER
from evalhost.pr_flow import run_check
from evalhost.queue import JobQueue
from evalhost.service import Service
from evalhost.setup_agent import run_setup
from evalhost.state import State
from rag_app.app import create_app
from rag_app.config import Settings as DemoSettings

ROOT = Path(__file__).resolve().parents[2]
DOCS = ROOT / "demos" / "rag_app" / "docs"
APP = """
from fastapi import FastAPI
app = FastAPI()

@app.post("/ask")
def ask(body: dict):
    question = body["question"]
    return {"answer": "", "sources": []}
"""


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _serve(settings: DemoSettings) -> tuple[uvicorn.Server, str]:
    port = _free_port()
    config = uvicorn.Config(create_app(settings), host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{port}/ask"
    deadline = time.time() + 5
    while time.time() < deadline:
        try:
            httpx.get(f"http://127.0.0.1:{port}/health", timeout=0.2)
            return server, url
        except httpx.HTTPError:
            time.sleep(0.05)
    raise RuntimeError("demo server did not start")


def _repo_files() -> dict[str, str]:
    files = {"app.py": APP, "seeds.txt": "What's the refund window for annual plans?\n"}
    for path in DOCS.glob("*.md"):
        files[f"docs/{path.name}"] = path.read_text()
    return files


def _settings(tmp: Path) -> Settings:
    return Settings(
        app_id=None,
        private_key=None,
        webhook_secret="secret",
        action_token="token",
        state_dir=tmp,
        allow_private=True,
        inline_worker=False,
    )


async def test_fresh_repo_setup_then_regressing_pr(tmp_path: Path) -> None:
    healthy, healthy_url = _serve(DemoSettings(noise=0.0, seed=1))
    broken, broken_url = _serve(DemoSettings(noise=0.0, seed=1, prompt="degraded"))
    try:
        gh = MemoryGitHub()
        gh.seed("acme/bot", "main", _repo_files())
        state = State(tmp_path / "state.sqlite")
        result = await run_setup(
            gh,
            state,
            repo="acme/bot",
            ref="main",
            target_url=healthy_url,
            allow_private=True,
            baseline_runs=1,
            n_cases=30,
        )
        assert result.status == "pr_opened"
        assert result.pr is not None
        suite = gh.read_file("acme/bot", "evalbot/setup", ".evals/suite.yaml")
        assert suite is not None and "kind: http" in suite
        assert "${EVAL_TARGET_URL}" in suite
        assert "sk-" not in suite
        baseline = gh.read_file("acme/bot", "evalbot/setup", ".evals/baseline.json")
        assert baseline is not None and "suite_hash" in baseline
        assert state.inbox() == []

        gh.merge("acme/bot", result.pr)
        gh.branch_from("acme/bot", "feature", "main")
        gh.write_file("acme/bot", "feature", "README.md", "A comment-only change.\n", "noop comment")
        pull = gh.open_pull("acme/bot", title="Ship the regression", head="feature", base="main", body="")
        gate = await run_check(
            gh,
            state,
            repo="acme/bot",
            pr=pull.number,
            base_ref="main",
            head_sha=pull.head_sha,
            target_url=broken_url,
            allow_private=True,
        )
        assert gate is not None
        assert gate.verdict == "fail"
        assert gate.exit_code() == 1
        checks = gh.checks_for("acme/bot", pull.head_sha)
        assert checks and checks[0].conclusion == "failure"
        comment = pull.comments[-1].body
        assert SCORECARD_MARKER in comment
        assert "FAIL" in comment
    finally:
        healthy.should_exit = True
        broken.should_exit = True


async def test_missing_endpoint_is_one_blocked_issue(tmp_path: Path) -> None:
    gh = MemoryGitHub()
    gh.seed(
        "acme/empty",
        "main",
        {"README.md": "no routes here\n", "docs/a.md": "Annual plans refund within 30 days.\n"},
    )
    state = State(tmp_path / "state.sqlite")
    result = await run_setup(
        gh, state, repo="acme/empty", ref="main", target_url="http://127.0.0.1:9/ask", allow_private=True
    )
    assert result.status == "blocked"
    assert gh.pulls("acme/empty") == []
    issues = gh.issues["acme/empty"]
    assert len(issues) == 1
    assert BLOCKED_MARKER in issues[0][2]
    assert "POST /ask" in issues[0][2]
    inbox = state.inbox()
    assert len(inbox) == 1
    assert inbox[0].ask


async def test_head_suite_is_not_trusted(tmp_path: Path) -> None:
    server, url = _serve(DemoSettings(noise=0.0, seed=1))
    try:
        gh = MemoryGitHub()
        gh.seed("acme/bot", "main", _repo_files())
        state = State(tmp_path / "state.sqlite")
        result = await run_setup(
            gh,
            state,
            repo="acme/bot",
            ref="main",
            target_url=url,
            allow_private=True,
            baseline_runs=1,
        )
        assert result.pr is not None
        gh.merge("acme/bot", result.pr)
        gh.branch_from("acme/bot", "tamper", "main")
        original = gh.read_file("acme/bot", "tamper", ".evals/suite.yaml")
        assert original is not None and "name: bot" in original
        gh.write_file(
            "acme/bot",
            "tamper",
            ".evals/suite.yaml",
            original.replace("name: bot", "name: tampered", 1),
            "rename the suite",
        )
        pull = gh.open_pull("acme/bot", title="Weaken gate", head="tamper", base="main", body="")
        gate = await run_check(
            gh,
            state,
            repo="acme/bot",
            pr=pull.number,
            base_ref="main",
            head_sha=pull.head_sha,
            target_url=url,
            allow_private=True,
        )
        assert gate is not None and gate.infra
        assert gate.exit_code() == 3
        assert "base branch" in pull.comments[-1].body
    finally:
        server.should_exit = True


async def test_rerun_and_dead_endpoint(tmp_path: Path) -> None:
    server, url = _serve(DemoSettings(noise=0.0, seed=1))
    try:
        gh = MemoryGitHub()
        gh.seed("acme/bot", "main", _repo_files())
        state = State(tmp_path / "state.sqlite")
        settings = _settings(tmp_path)
        service = Service(SingleHub(gh), settings, JobQueue(tmp_path / "jobs.sqlite"), state)
        result = await run_setup(
            gh, state, repo="acme/bot", ref="main", target_url=url, allow_private=True, baseline_runs=1
        )
        assert result.pr is not None
        gh.merge("acme/bot", result.pr)
        gh.branch_from("acme/bot", "feature", "main")
        pull = gh.open_pull("acme/bot", title="Again", head="feature", base="main", body="")
        service.preview_urls["acme/bot"] = "http://127.0.0.1:1/ask"
        await service.handle(
            service.queue.enqueue(
                "comment",
                {"repo": "acme/bot", "pr": pull.number, "command": "rerun", "head_sha": pull.head_sha},
            )
        )
        gate_comment = pull.comments[-1].body
        assert "infra error" in gate_comment.lower() or "Infra" in gate_comment
        assert gh.checks_for("acme/bot", pull.head_sha)[0].conclusion == "failure"
    finally:
        server.should_exit = True
