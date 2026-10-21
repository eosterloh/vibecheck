from __future__ import annotations

import hashlib
import hmac
import json
import time
from pathlib import Path

from fastapi.testclient import TestClient

from evalcore.cost import sample_note, stratified_subset, unsampled_verdict
from evalcore.generate.docs import Doc
from evalcore.models import Case
from evalhost.billing import allow_pr_run, checkout_url, plan, plan_from_event, verify_stripe_signature
from evalhost.config import NotConfigured, Settings
from evalhost.github import GitHubError, MemoryGitHub, SingleHub
from evalhost.proposals import new_doc_paths, proposal_comment, propose_cases
from evalhost.queue import JobQueue
from evalhost.service import Service
from evalhost.state import OrgUsage, State
from evalhost.web import create_app


def test_plan_limits_block_without_passing(monkeypatch) -> None:
    monkeypatch.delenv("STRIPE_SECRET_KEY", raising=False)
    assert plan("team").price_usd == 49
    assert plan("scale").pr_runs == 5000
    assert allow_pr_run(OrgUsage("acme/bot", "free", 50, 0))
    assert "not a pass" in (allow_pr_run(OrgUsage("acme/bot", "free", 1, 5)) or "")
    assert allow_pr_run(OrgUsage("acme/bot", "team", 10, 1)) is None
    try:
        checkout_url("team")
    except NotConfigured as exc:
        assert "STRIPE_SECRET_KEY" in str(exc)
    else:
        raise AssertionError("checkout should refuse without a key")


def test_stripe_event_sets_the_plan(tmp_path: Path, monkeypatch) -> None:
    secret = "whsec_test"
    monkeypatch.setenv("STRIPE_WEBHOOK_SECRET", secret)
    event = {
        "type": "checkout.session.completed",
        "data": {"object": {"metadata": {"plan": "team", "repo": "acme/bot"}}},
    }
    body = json.dumps(event).encode()
    stamp = str(int(time.time()))
    signature = hmac.new(secret.encode(), f"{stamp}.".encode() + body, hashlib.sha256).hexdigest()
    assert verify_stripe_signature(body, f"t={stamp},v1={signature}", secret)
    assert not verify_stripe_signature(body, "t=1,v1=nope", secret)
    assert plan_from_event(event) == "team"
    settings = Settings(None, None, "wh", "act", tmp_path, True, False)
    service = Service(
        SingleHub(MemoryGitHub()), settings, JobQueue(tmp_path / "q.sqlite"), State(tmp_path / "s.sqlite")
    )
    client = TestClient(create_app(service, settings))
    ok = client.post(
        "/stripe/webhook", content=body, headers={"Stripe-Signature": f"t={stamp},v1={signature}"}
    )
    assert ok.status_code == 200
    assert service.state.usage("acme/bot").plan == "team"


def test_over_limit_check_does_not_pass(tmp_path: Path) -> None:
    gh = MemoryGitHub()
    gh.seed("acme/bot", "main", {"README.md": "x\n"})
    gh.branch_from("acme/bot", "feature", "main")
    pull = gh.open_pull("acme/bot", title="t", head="feature", base="main", body="")
    state = State(tmp_path / "state.sqlite")
    state.set_usage("acme/bot", plan="free", pr_runs=50, spend_usd=0)
    settings = Settings(None, None, "wh", "act", tmp_path, True, False)
    service = Service(SingleHub(gh), settings, JobQueue(tmp_path / "q.sqlite"), state)
    job = service.queue.enqueue(
        "pull_request",
        {
            "repo": "acme/bot",
            "pr": pull.number,
            "head_sha": pull.head_sha,
            "base_ref": "main",
            "target_url": "http://169.254.169.254/",
        },
    )
    import asyncio

    asyncio.run(service.handle(job))
    assert "not a pass" in pull.comments[-1].body
    assert gh.checks_for("acme/bot", pull.head_sha)[0].conclusion == "failure"
    assert state.usage("acme/bot").pr_runs == 50


def test_github_outage_is_a_failed_job(tmp_path: Path) -> None:
    class Down(MemoryGitHub):
        def upsert_comment(self, repo: str, pr: int, body: str, *, marker: str):
            raise GitHubError("timeout")

    gh = Down()
    gh.seed("acme/bot", "main", {"README.md": "x\n"})
    gh.branch_from("acme/bot", "feature", "main")
    pull = gh.open_pull("acme/bot", title="t", head="feature", base="main", body="")
    state = State(tmp_path / "state.sqlite")
    state.set_usage("acme/bot", plan="free", pr_runs=50, spend_usd=0)
    settings = Settings(None, None, "wh", "act", tmp_path, True, False)
    service = Service(SingleHub(gh), settings, JobQueue(tmp_path / "q.sqlite"), state)
    service.queue.enqueue(
        "pull_request",
        {"repo": "acme/bot", "pr": pull.number, "head_sha": "sha", "base_ref": "main"},
    )
    import asyncio

    asyncio.run(service.drain())
    assert service.queue.counts().get("error") == 1
    assert service.queue.counts().get("done", 0) == 0


def test_subset_cannot_pass_and_docs_propose_cases() -> None:
    cases = [
        Case(id=f"c{i}", input=f"q{i}", origin="generated" if i % 2 == 0 else "out_of_scope")
        for i in range(10)
    ]
    kept = stratified_subset(cases, 4, seed=1)
    assert len(kept) == 4
    assert unsampled_verdict("pass") == "warn"
    assert unsampled_verdict("fail") == "fail"
    assert "cannot pass" in sample_note(4, 10)
    docs = [
        Doc(
            id="billing",
            path="docs/billing.md",
            title="Billing",
            text="Annual plans can be refunded within 30 days of purchase.",
            line_start=1,
            line_end=1,
        )
    ]
    proposed = propose_cases(docs, 2)
    assert proposed
    assert "evalbot-proposals" in proposal_comment(proposed)
    assert new_doc_paths({"docs/a.md": "old"}, {"docs/a.md": "new", "README.md": "x"}) == ["docs/a.md"]
