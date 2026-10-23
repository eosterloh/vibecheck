from __future__ import annotations

import hashlib
import hmac
import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from evalhost.config import Settings
from evalhost.discover import discover
from evalhost.github import MemoryGitHub, SingleHub, app_jwt
from evalhost.queue import JobQueue
from evalhost.service import Service, jobs_for_event
from evalhost.ssrf import SsrfError, check_outbound
from evalhost.state import State
from evalhost.web import create_app, verify_signature

APP = """
from fastapi import FastAPI
app = FastAPI()

@app.get("/health")
def health():
    return {"ok": True}

@app.post("/ask")
def ask(body: dict):
    question = body["question"]
    return {"answer": question}
"""


def test_discover_ignores_health_and_tests() -> None:
    found = discover(
        {
            "app.py": APP,
            "tests/test_app.py": '@app.post("/ask")\n',
            "other.py": '@app.post("/chat")\ndef chat(body):\n    return {"prompt": body["prompt"]}\n',
        }
    )
    paths = {(item.method, item.path) for item in found}
    assert paths == {("POST", "/ask"), ("POST", "/chat")}
    ask = next(item for item in found if item.path == "/ask")
    assert "question" in ask.body_template


def test_ssrf_blocks_metadata_and_loopback() -> None:
    with pytest.raises(SsrfError):
        check_outbound("http://169.254.169.254/latest/meta-data", allow_private=True)
    with pytest.raises(SsrfError):
        check_outbound("http://127.0.0.1:9/", allow_private=False)
    check_outbound("http://127.0.0.1:9/", allow_private=True)
    with pytest.raises(SsrfError):
        check_outbound("file:///etc/passwd", allow_private=True)


def test_queue_cancels_older_sha_and_is_idempotent(tmp_path: Path) -> None:
    queue = JobQueue(tmp_path / "jobs.sqlite")
    first = queue.enqueue("pull_request", {"repo": "a/b", "pr": 1, "head_sha": "aaa"})
    again = queue.enqueue("pull_request", {"repo": "a/b", "pr": 1, "head_sha": "aaa"})
    assert again.id == first.id
    second = queue.enqueue("pull_request", {"repo": "a/b", "pr": 1, "head_sha": "bbb"})
    assert queue.status(first.id) == "cancelled"
    claimed = queue.claim()
    assert claimed is not None and claimed.id == second.id


def test_queue_runs_twenty_jobs_once(tmp_path: Path) -> None:
    queue = JobQueue(tmp_path / "jobs.sqlite")
    for i in range(20):
        queue.enqueue("noop", {"repo": "a/b", "pr": i, "head_sha": str(i)})
    seen: list[int] = []
    while (job := queue.claim()) is not None:
        seen.append(job.id)
        queue.finish(job.id)
    assert len(seen) == 20
    assert queue.counts()["done"] == 20


def test_webhook_signature_and_pull_request_event(tmp_path: Path) -> None:
    secret = "test-secret"
    settings = Settings(
        app_id=None,
        private_key=None,
        webhook_secret=secret,
        action_token="action-token",
        state_dir=tmp_path,
        allow_private=True,
        inline_worker=False,
    )
    gh = MemoryGitHub()
    service = Service(
        SingleHub(gh), settings, JobQueue(tmp_path / "jobs.sqlite"), State(tmp_path / "state.sqlite")
    )
    api = TestClient(create_app(service, settings))
    body = json.dumps(
        {
            "action": "opened",
            "repository": {"full_name": "acme/bot"},
            "installation": {"id": 9},
            "pull_request": {
                "number": 4,
                "base": {"ref": "main"},
                "head": {"ref": "feature", "sha": "deadbeef"},
            },
        }
    ).encode()
    sig = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    bad = api.post(
        "/webhook",
        content=body,
        headers={"X-GitHub-Event": "pull_request", "X-Hub-Signature-256": "sha256=nope"},
    )
    assert bad.status_code == 401
    ok = api.post(
        "/webhook",
        content=body,
        headers={"X-GitHub-Event": "pull_request", "X-Hub-Signature-256": sig},
    )
    assert ok.status_code == 200
    assert verify_signature(body, secret, sig)
    job = service.queue.claim()
    assert job is not None
    assert job.kind == "pull_request"
    assert job.payload["head_sha"] == "deadbeef"


def test_setup_pull_is_not_a_check_event() -> None:
    specs = jobs_for_event(
        "pull_request",
        {
            "action": "opened",
            "repository": {"full_name": "acme/bot"},
            "pull_request": {
                "number": 1,
                "base": {"ref": "main"},
                "head": {"ref": "evalbot/setup", "sha": "a"},
            },
        },
    )
    assert specs == []


def test_app_jwt_roundtrip() -> None:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    token = app_jwt("4321", pem, now=int(time.time()))
    import jwt

    claims = jwt.decode(token, key.public_key(), algorithms=["RS256"])
    assert claims["iss"] == "4321"
