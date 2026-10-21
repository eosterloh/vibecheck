from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from evalcore.models import Case, HttpTarget, Suite
from evalhost.config import NotConfigured, Settings
from evalhost.github import MemoryGitHub, SingleHub
from evalhost.migrate import open_migration_pr
from evalhost.queue import JobQueue
from evalhost.review import apply_review
from evalhost.secrets import decrypt, encrypt, load_key
from evalhost.service import Service
from evalhost.state import State
from evalhost.web import create_app

FIXTURE = Path(__file__).resolve().parents[2] / "core" / "tests" / "fixtures" / "openai" / "string_check.json"
KEY = b"0123456789abcdef0123456789abcdef"
NONCE = b"abcdefghijkl"


def test_encrypt_roundtrip_and_known_layout() -> None:
    token = encrypt("sk-test-secret", KEY, nonce=NONCE)
    assert decrypt(token, KEY) == "sk-test-secret"
    raw = __import__("base64").b64decode(token)
    assert raw[:12] == NONCE
    with pytest.raises(NotConfigured):
        load_key("")


def test_review_drop_and_edit_refuses_empty() -> None:
    suite = Suite(
        name="docs",
        target=HttpTarget(url="${EVAL_TARGET_URL}"),
        cases=[
            Case(id="a", input="one", reference="1"),
            Case(id="b", input="two", reference="2"),
        ],
    )
    updated = apply_review(suite, [{"op": "drop", "id": "b"}, {"op": "edit", "id": "a", "input": "one?"}])
    assert [case.id for case in updated.cases] == ["a"]
    assert updated.cases[0].input == "one?"
    with pytest.raises(ValueError, match="every case"):
        apply_review(updated, [{"op": "drop", "id": "a"}])


def test_migration_pr_does_not_keep_a_key(tmp_path: Path) -> None:
    bundle = json.loads(FIXTURE.read_text())
    bundle["api_key"] = "sk-live-should-not-land"
    gh = MemoryGitHub()
    gh.seed("acme/bot", "main", {"README.md": "hi\n"})
    number = open_migration_pr(gh, repo="acme/bot", ref="main", bundle=bundle)
    suite = gh.read_file("acme/bot", "evalbot/migrate", ".evals/suite.yaml")
    report = gh.read_file("acme/bot", "evalbot/migrate", ".evals/MIGRATION_REPORT.md")
    assert suite is not None and "sk-live" not in suite
    assert report is not None and "sk-live" not in report
    assert number == 1

    settings = Settings(None, None, "whsec", "action", tmp_path, True, False)
    service = Service(
        SingleHub(gh), settings, JobQueue(tmp_path / "jobs.sqlite"), State(tmp_path / "state.sqlite")
    )
    client = TestClient(create_app(service, settings))
    leaked = client.post("/migrate", json={"repo": "acme/bot", "api_key": "sk-live-should-not-land"})
    assert leaked.status_code == 400
    assert "sk-live" not in leaked.text
    stored = (tmp_path / "state.sqlite").read_bytes()
    assert b"sk-live" not in stored
