from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import tempfile
import threading
import time
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from evalcore.cost import sample_note, stratified_subset, unsampled_verdict
from evalcore.generate.docs import Doc
from evalcore.models import Case, CaseResult, GateConfig, HttpTarget, Response, RunResult, Score, Suite
from evalcore.runner import RunOptions
from evalcore.suite_io import save_suite, suite_hash
from evalhost.billing import allow_pr_run, checkout_url, plan, plan_from_event, verify_stripe_signature
from evalhost.budget import run_within_budget, sample_size
from evalhost.config import NotConfigured, Settings
from evalhost.github import GitHubError, MemoryGitHub, SingleHub
from evalhost.pr_flow import run_check
from evalhost.proposals import new_doc_paths, proposal_comment, propose_cases
from evalhost.queue import JobQueue
from evalhost.review import commit_review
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
        checkout_url(
            "team", repo="acme/bot", success_url="https://app.example/ok", cancel_url="https://app.example/no"
        )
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


def test_checkout_posts_to_stripe(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STRIPE_SECRET_KEY", "sk_test_example")
    monkeypatch.setenv("STRIPE_PRICE_TEAM", "price_team")

    def handler(request: httpx.Request) -> httpx.Response:
        body = request.content.decode()
        assert "price_team" in body
        assert "metadata%5Bplan%5D=team" in body or "metadata[plan]=team" in body
        assert "acme%2Fbot" in body or "acme/bot" in body
        return httpx.Response(200, json={"url": "https://checkout.stripe.com/c/pay_test"})

    url = checkout_url(
        "team",
        repo="acme/bot",
        success_url="https://app.example/ok",
        cancel_url="https://app.example/no",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    assert url == "https://checkout.stripe.com/c/pay_test"


def test_twenty_workers_finish_each_job_once(tmp_path: Path) -> None:
    queue = JobQueue(tmp_path / "jobs.sqlite")
    for i in range(20):
        queue.enqueue("noop", {"repo": "a/b", "pr": i, "head_sha": str(i)})

    def worker() -> None:
        while True:
            job = queue.claim()
            if job is None:
                return
            queue.finish(job.id)

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert queue.counts()["done"] == 20


def test_worker_drains_a_queued_setup(tmp_path: Path) -> None:
    gh = MemoryGitHub()
    gh.seed("acme/empty", "main", {"README.md": "no route\n"})
    settings = Settings(None, None, "wh", "act", tmp_path, True, True)
    service = Service(SingleHub(gh), settings, JobQueue(tmp_path / "q.sqlite"), State(tmp_path / "s.sqlite"))
    service.queue.enqueue("setup", {"repo": "acme/empty", "ref": "main"})
    api = create_app(service, settings, start_worker=True)
    with TestClient(api):
        for _ in range(40):
            if service.queue.counts().get("done"):
                break
            time.sleep(0.05)
    assert service.queue.counts().get("done") == 1
    assert gh.issues["acme/empty"]


def test_review_commit_opens_a_pull_request(tmp_path: Path) -> None:
    suite = Suite(
        name="bot",
        target=HttpTarget(url="${EVAL_TARGET_URL}"),
        cases=[Case(id="a", input="one"), Case(id="b", input="two")],
    )
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "suite.yaml"
        save_suite(suite, path)
        text = path.read_text()
    gh = MemoryGitHub()
    gh.seed("acme/bot", "main", {".evals/suite.yaml": text})
    number = commit_review(gh, repo="acme/bot", ref="main", operations=[{"op": "drop", "id": "b"}])
    written = gh.read_file("acme/bot", "evalbot/suite-review", ".evals/suite.yaml")
    assert number == 1
    assert written is not None and "id: b" not in written and "id: a" in written


async def test_doc_proposal_does_not_change_a_pass(tmp_path: Path) -> None:
    suite = Suite(
        name="bot",
        target=HttpTarget(url="${EVAL_TARGET_URL}"),
        metrics=["correctness"],
        gate=GateConfig(gated=["correctness"]),
        cases=[Case(id="a", input="q", reference="yes")],
    )
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "suite.yaml"
        save_suite(suite, path)
        text = path.read_text()
    digest = suite_hash(suite)
    run = RunResult(
        run_id="base-1",
        suite_name="bot",
        suite_hash=digest,
        target="POST",
        cases=[
            CaseResult(case_id="a", response=Response(answer="yes"), scores={"correctness": Score(value=1.0)})
        ],
    )
    gh = MemoryGitHub()
    gh.seed(
        "acme/bot",
        "main",
        {
            ".evals/suite.yaml": text,
            ".evals/baseline.json": json.dumps(
                {
                    "suite_name": "bot",
                    "suite_hash": digest,
                    "runs": [run.model_dump(mode="json")],
                    "noise": {},
                }
            ),
            "docs/billing.md": "Annual plans refund within 30 days.\n",
        },
    )
    gh.branch_from("acme/bot", "feature", "main")
    gh.write_file(
        "acme/bot",
        "feature",
        "docs/billing.md",
        "Annual plans can be refunded within 30 days of purchase. A new fact.\n",
        "docs",
    )
    pull = gh.open_pull("acme/bot", title="docs", head="feature", base="main", body="")
    gate = await run_check(
        gh,
        State(tmp_path / "state.sqlite"),
        repo="acme/bot",
        pr=pull.number,
        base_ref="main",
        head_sha=pull.head_sha,
        target_url=None,
        allow_private=True,
        uploaded_run=run,
    )
    assert gate is not None and gate.verdict == "pass"
    assert any("evalbot-proposals" in comment.body for comment in pull.comments)


def test_accept_rolls_the_latest_run_into_the_baseline(tmp_path: Path) -> None:
    from evalhost.pr_flow import accept_run

    suite = Suite(
        name="bot",
        target=HttpTarget(url="${EVAL_TARGET_URL}"),
        metrics=["correctness"],
        cases=[Case(id="a", input="q", reference="yes")],
    )
    digest = suite_hash(suite)
    base = RunResult(
        run_id="base-1",
        suite_name="bot",
        suite_hash=digest,
        target="POST",
        cases=[
            CaseResult(case_id="a", response=Response(answer="yes"), scores={"correctness": Score(value=1.0)})
        ],
    )
    accepted = base.model_copy(update={"run_id": "pr-1", "label": "pr"})
    gh = MemoryGitHub()
    gh.seed(
        "acme/bot",
        "main",
        {
            ".evals/baseline.json": json.dumps(
                {
                    "suite_name": "bot",
                    "suite_hash": digest,
                    "runs": [base.model_dump(mode="json")],
                    "noise": {},
                }
            )
        },
    )
    message = accept_run(gh, repo="acme/bot", base_ref="main", run=accepted, keep=3)
    stored = gh.read_file("acme/bot", "main", ".evals/baseline.json")
    assert stored is not None and "pr-1" in stored and "base-1" in stored
    assert "2 runs" in message


async def test_budget_stop_skips_later_chunks() -> None:
    async def runner(suite: Suite, opts: RunOptions) -> RunResult:
        del opts
        return RunResult(
            run_id="chunk",
            suite_name=suite.name,
            suite_hash="h",
            target="x",
            cost_usd=1.0,
            cases=[
                CaseResult(
                    case_id=case.id, response=Response(answer="a"), scores={"correctness": Score(value=1.0)}
                )
                for case in suite.cases
            ],
        )

    suite = Suite(
        name="bot",
        target=HttpTarget(url="${EVAL_TARGET_URL}"),
        cases=[Case(id=f"c{i}", input="q") for i in range(20)],
    )
    _result, stopped = await run_within_budget(suite, RunOptions(), 1.5, chunk=8, runner=runner)
    assert stopped
    assert sample_size(40, 0.1) == 5
    assert sample_size(10, 100) is None
    await asyncio.sleep(0)
