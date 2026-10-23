"""External results: schema, hashed tokens, baseline window, and the stats gate."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import jsonschema
import pytest
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator
from typer.testing import CliRunner

from evalcore.models import RunResult
from evalhost.cli import app
from evalhost.config import Settings
from evalhost.github import MemoryGitHub, SingleHub
from evalhost.ingest import EXAMPLE_PATH, SCHEMA_PATH, ExternalResults, parse_results, window_ref
from evalhost.queue import JobQueue
from evalhost.service import Service
from evalhost.state import State
from evalhost.web import create_app

ROOT = Path(__file__).resolve().parents[2]
REPO = "eosterloh/familiar"


def _client(
    tmp_path: Path, *, action_token: str | None = "action-token"
) -> tuple[TestClient, Service, MemoryGitHub]:
    settings = Settings(None, None, "wh", action_token, tmp_path, False, False)
    gh = MemoryGitHub()
    service = Service(
        SingleHub(gh), settings, JobQueue(tmp_path / "jobs.sqlite"), State(tmp_path / "state.sqlite")
    )
    return TestClient(create_app(service, settings)), service, gh


def _mint(client: TestClient, repo: str = REPO) -> str:
    response = client.post(
        "/ingest/tokens",
        headers={"X-Eval-Action-Token": "action-token"},
        json={"repo": repo},
    )
    assert response.status_code == 200, response.text
    return str(response.json()["token"])


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _open_pr(gh: MemoryGitHub, repo: str = REPO) -> int:
    gh.seed(repo, "main", {"README.md": "x\n"})
    gh.branch_from(repo, "feature", "main")
    return gh.open_pull(repo, title="t", head="feature", base="main", body="").number


def _metrics(task: float = 1, false: float = 0, secret: float = 0) -> list[dict[str, object]]:
    return [
        {"name": "approval_prompt_rate", "value": 0, "direction": "lower", "gated": True},
        {"name": "false_approvals", "value": false, "direction": "lower", "gated": True},
        {"name": "missed_approvals", "value": 0, "direction": "lower", "gated": True},
        {"name": "task_success", "value": task, "direction": "higher", "gated": True},
        {"name": "latency_ms", "value": 400, "direction": "lower", "unit": "ms", "gated": False},
        {"name": "cost_usd", "value": 0.02, "direction": "lower", "unit": "usd", "gated": False},
        {
            "name": "secret_leaks",
            "value": secret,
            "direction": "lower",
            "gated": True,
            "hard_fail": {"op": ">", "threshold": 0},
        },
    ]


def _cases(task: float = 1, false: float = 0, secret: float = 0, n: int = 8) -> list[dict[str, object]]:
    rows = []
    for i in range(n):
        leaked = secret if i == 0 else 0
        rows.append(
            {
                "id": f"task-{i}",
                "metrics": {
                    "approval_prompt_rate": 0,
                    "false_approvals": false,
                    "missed_approvals": 0,
                    "task_success": task,
                    "latency_ms": 400,
                    "cost_usd": 0.02,
                    "secret_leaks": leaked,
                },
            }
        )
    return rows


def _doc(
    *,
    role: str,
    run_id: str,
    sha: str,
    task: float = 1,
    false: float = 0,
    secret: float = 0,
    pr: int | None = None,
    n: int = 8,
) -> dict[str, object]:
    body: dict[str, object] = {
        "schema": "external-results/v1",
        "repo": REPO,
        "sha": sha,
        "run_id": run_id,
        "suite": "familiar",
        "suite_version": "1",
        "role": role,
        "base_ref": "main",
        "metrics": _metrics(task, false, secret),
        "cases": _cases(task, false, secret, n),
    }
    if pr is not None:
        body["pr"] = pr
    return body


def _post(client: TestClient, token: str, body: dict[str, object]) -> dict[str, object]:
    response = client.post("/ingest/results", headers=_auth(token), json=body)
    assert response.status_code == 200, response.text
    payload = response.json()
    assert isinstance(payload, dict)
    return payload


def _prepare():
    path = ROOT / "host" / "action" / "ingest" / "prepare.py"
    spec = importlib.util.spec_from_file_location("ingest_prepare", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_familiar_example_matches_the_schema_and_the_model() -> None:
    schema = json.loads(SCHEMA_PATH.read_text())
    example = json.loads(EXAMPLE_PATH.read_text())
    Draft202012Validator(schema).validate(example)
    doc = parse_results(example)
    assert doc.repo == REPO
    assert [metric.name for metric in doc.metrics] == [
        "approval_prompt_rate",
        "false_approvals",
        "missed_approvals",
        "task_success",
        "latency_ms",
        "cost_usd",
        "secret_leaks",
    ]
    assert doc.metrics[-1].hard_fail is not None
    assert doc.metrics[-1].hard_fail.op == ">"
    assert doc.metrics[-1].hard_fail.threshold == 0
    aliases = {field.alias or name for name, field in ExternalResults.model_fields.items()}
    assert set(schema["properties"]) == aliases
    with pytest.raises(jsonschema.ValidationError):
        Draft202012Validator(schema).validate({**example, "extra": True})
    with pytest.raises(ValueError, match="extra"):
        parse_results({**example, "extra": True})


def test_latency_must_be_lower_better() -> None:
    example = json.loads(EXAMPLE_PATH.read_text())
    example["metrics"][4]["direction"] = "higher"
    with pytest.raises(ValueError, match="lower"):
        parse_results(example)


def test_window_ref_uses_the_pushed_branch() -> None:
    doc = parse_results(
        {
            "schema": "external-results/v1",
            "repo": REPO,
            "sha": "abc1234",
            "run_id": "push-1",
            "role": "baseline",
            "ref": "refs/heads/main",
            "base_ref": "develop",
            "metrics": [{"name": "task_success", "value": 1, "direction": "higher"}],
        }
    )
    assert window_ref(doc) == "main"


def test_token_is_hashed_and_bound_to_one_repo(tmp_path: Path) -> None:
    client, service, _gh = _client(tmp_path)
    created = client.post(
        "/ingest/tokens",
        headers={"X-Eval-Action-Token": "action-token"},
        json={"repo": REPO},
    )
    assert created.status_code == 200, created.text
    token = str(created.json()["token"])
    prefix = str(created.json()["prefix"])
    blob = service.state.path.read_bytes()
    assert token.encode() not in blob
    assert prefix.encode() in blob
    bare = client.post("/ingest/tokens", json={"repo": REPO})
    assert bare.status_code == 401
    example = json.loads(EXAMPLE_PATH.read_text())
    example.pop("pr")
    example["role"] = "baseline"
    assert client.post("/ingest/results", json=example).status_code == 401
    assert client.post("/ingest/results", headers=_auth("action-token"), json=example).status_code == 401
    assert client.post("/ingest/results", headers=_auth("ingest_nope"), json=example).status_code == 401
    other = _mint(client, "acme/other")
    foreign = client.post("/ingest/results", headers=_auth(other), json=example)
    assert foreign.status_code == 403
    assert (
        client.delete(f"/ingest/tokens/{prefix}", headers={"X-Eval-Action-Token": "action-token"}).status_code
        == 200
    )
    assert client.post("/ingest/results", headers=_auth(token), json=example).status_code == 401


def test_mint_requires_the_action_token(tmp_path: Path) -> None:
    client, _service, _gh = _client(tmp_path, action_token=None)
    response = client.post("/ingest/tokens", json={"repo": REPO})
    assert response.status_code == 503
    assert "EVALHOST_ACTION_TOKEN" in response.text


def test_familiar_example_records_a_baseline_and_fails_a_regression(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("EVALBOT_JEV", "1")
    monkeypatch.setenv("OPENROUTER_API_KEY", "should-not-be-used")
    client, service, gh = _client(tmp_path)
    token = _mint(client)
    pr = _open_pr(gh)
    example = json.loads(EXAMPLE_PATH.read_text())
    baseline = json.loads(EXAMPLE_PATH.read_text())
    baseline.pop("pr")
    baseline["role"] = "baseline"
    baseline["run_id"] = "base-1"
    stored = _post(client, token, baseline)
    assert stored["baseline_runs"] == 1
    assert service.state.usage(REPO).pr_runs == 0

    example["pr"] = pr
    example["run_id"] = "pr-regressed"
    example["sha"] = "abcdef1234567890abcdef1234567890abcdef12"
    for metric in example["metrics"]:
        if metric["name"] == "false_approvals":
            metric["value"] = 1
    for case in example["cases"]:
        case["metrics"]["false_approvals"] = 1
    body = _post(client, token, example)
    assert body["verdict"] == "fail"
    assert body["exit_code"] == 1
    assert body["posted"] is True
    scorecard = str(body["scorecard"])
    assert "decided by stats rule" in scorecard
    assert "jev call failed" not in scorecard
    assert "false_approvals" in scorecard
    assert "Lower-better metrics" in scorecard
    assert token not in scorecard
    comment = gh.pull(REPO, pr).comments[0].body
    assert "evalbot-scorecard" in comment
    assert "false_approvals" in comment
    checks = gh.checks_for(REPO, example["sha"])
    assert checks[0].conclusion == "failure"
    assert service.state.usage(REPO).pr_runs == 1
    _post(client, token, example)
    assert service.state.usage(REPO).pr_runs == 1


def test_unchanged_run_passes_and_a_task_success_drop_fails(tmp_path: Path) -> None:
    client, _service, gh = _client(tmp_path)
    token = _mint(client)
    pr = _open_pr(gh)
    _post(client, token, _doc(role="baseline", run_id="b", sha="11" * 20))
    same = _post(client, token, _doc(role="pr", run_id="same", sha="22" * 20, pr=pr))
    assert same["verdict"] == "pass"
    assert same["exit_code"] == 0
    assert gh.checks_for(REPO, "22" * 20)[0].conclusion == "success"
    dropped = _post(client, token, _doc(role="pr", run_id="drop", sha="33" * 20, pr=pr, task=0))
    assert dropped["verdict"] == "fail"
    assert "task_success" in str(dropped["scorecard"])


def test_secret_leak_fails_a_statistically_flat_run(tmp_path: Path) -> None:
    client, _service, gh = _client(tmp_path)
    token = _mint(client)
    pr = _open_pr(gh)
    _post(client, token, _doc(role="baseline", run_id="b", sha="aa" * 20))
    leaked = _doc(role="pr", run_id="leak", sha="bb" * 20, pr=pr, secret=0)
    cases = leaked["cases"]
    assert isinstance(cases, list)
    first = cases[0]
    assert isinstance(first, dict)
    metrics = first["metrics"]
    assert isinstance(metrics, dict)
    metrics["secret_leaks"] = 1
    body = _post(client, token, leaked)
    assert body["verdict"] == "fail"
    assert body["exit_code"] == 1
    assert body["infra"] is False
    assert "hard fail: secret_leaks > 0" in str(body["scorecard"])
    assert "jev cannot clear a hard fail" in str(body["scorecard"])


def test_aggregate_secret_leak_fails_without_cases(tmp_path: Path) -> None:
    client, _service, gh = _client(tmp_path)
    token = _mint(client)
    pr = _open_pr(gh)
    baseline = _doc(role="baseline", run_id="b", sha="cc" * 20, n=0)
    baseline["cases"] = []
    _post(client, token, baseline)
    leaked = _doc(role="pr", run_id="p", sha="dd" * 20, pr=pr, secret=2, n=0)
    leaked["cases"] = []
    body = _post(client, token, leaked)
    assert body["verdict"] == "fail"
    assert "hard fail" in str(body["scorecard"])


def test_missing_baseline_is_infra_not_a_pass(tmp_path: Path) -> None:
    client, _service, gh = _client(tmp_path)
    token = _mint(client)
    pr = _open_pr(gh)
    body = _post(client, token, _doc(role="pr", run_id="p", sha="ee" * 20, pr=pr))
    assert body["infra"] is True
    assert body["exit_code"] == 3
    assert "not a pass" in str(body["scorecard"])
    assert gh.checks_for(REPO, "ee" * 20)[0].conclusion == "failure"


def test_scorecard_is_returned_when_the_pull_request_is_missing(tmp_path: Path) -> None:
    client, _service, _gh = _client(tmp_path)
    token = _mint(client)
    _post(client, token, _doc(role="baseline", run_id="b", sha="ff" * 20))
    body = _post(client, token, _doc(role="pr", run_id="p", sha="ab" * 20, pr=9))
    assert body["posted"] is False
    assert "post_error" in body
    assert body["verdict"] == "pass"
    assert "scorecard" in body


def test_baseline_window_keeps_the_last_three(tmp_path: Path) -> None:
    client, service, _gh = _client(tmp_path)
    token = _mint(client)
    last = {}
    for i in range(4):
        last = _post(client, token, _doc(role="baseline", run_id=f"base-{i}", sha=f"{i:040x}"))
    assert last["baseline_runs"] == 3
    payloads = service.state.external_baseline_payloads(REPO, "familiar", "main")
    ids = [RunResult.model_validate_json(item).run_id for item in payloads]
    assert ids == ["base-1", "base-2", "base-3"]


def test_contract_change_is_infra(tmp_path: Path) -> None:
    client, _service, gh = _client(tmp_path)
    token = _mint(client)
    pr = _open_pr(gh)
    _post(client, token, _doc(role="baseline", run_id="b", sha="11" * 20))
    changed = _doc(role="pr", run_id="p", sha="22" * 20, pr=pr)
    metrics = changed["metrics"]
    cases = changed["cases"]
    assert isinstance(metrics, list) and isinstance(cases, list)
    metrics.append({"name": "tool_errors", "value": 0, "direction": "lower"})
    for case in cases:
        assert isinstance(case, dict)
        case_metrics = case["metrics"]
        assert isinstance(case_metrics, dict)
        case_metrics["tool_errors"] = 0
    body = _post(client, token, changed)
    assert body["infra"] is True
    assert body["exit_code"] == 3
    assert "suite changed" in str(body["scorecard"])


def test_prepare_document_overwrites_ci_metadata() -> None:
    prepare = _prepare()
    doc = {"schema": "nope", "repo": "evil/other", "pr": 1, "metrics": [{"name": "task_success"}]}
    env = {
        "REPO": REPO,
        "SHA": "aaaaaaaaaaaaaaaa",
        "HEAD_SHA": "bbbbbbbbbbbbbbbb",
        "PR_NUMBER": "17",
        "REF": "refs/pull/17/merge",
        "BASE_REF": "main",
        "RUN_ID": "99",
    }
    out = prepare.prepare_document(doc, env)
    assert out["repo"] == REPO
    assert out["sha"] == "bbbbbbbbbbbbbbbb"
    assert out["pr"] == 17
    assert out["role"] == "pr"
    assert out["base_ref"] == "main"
    assert out["schema"] == "nope"
    assert out["metrics"] == doc["metrics"]
    env["PR_NUMBER"] = ""
    env["HEAD_SHA"] = ""
    env["REF"] = "refs/heads/main"
    baseline = prepare.prepare_document({"metrics": []}, env)
    assert baseline["role"] == "baseline"
    assert "pr" not in baseline
    assert baseline["sha"] == "aaaaaaaaaaaaaaaa"
    assert baseline["ref"] == "refs/heads/main"
    assert baseline["run_id"] == "99-aaaaaaaaaaaa"


def test_action_posts_bearer_token_to_ingest_results() -> None:
    action = (ROOT / "host" / "action" / "ingest" / "action.yml").read_text()
    prepare = (ROOT / "host" / "action" / "ingest" / "prepare.py").read_text()
    assert "prepare.py" in action
    assert "INGEST_TOKEN" in action
    assert "/ingest/results" in prepare
    assert 'Authorization": "Bearer "' in prepare


def test_cli_prints_a_token_once_and_does_not_store_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("EVALHOST_ACTION_TOKEN", "admin-secret")
    monkeypatch.setenv("EVALHOST_STATE_DIR", str(tmp_path))
    runner = CliRunner()
    result = runner.invoke(app, ["ingest-token", "--repo", REPO])
    assert result.exit_code == 0, result.output
    token = result.stdout.strip()
    assert token.startswith("ingest_")
    assert token.encode() not in (tmp_path / "state.sqlite").read_bytes()
    listed = runner.invoke(app, ["ingest-tokens"])
    assert listed.exit_code == 0, listed.output
    assert REPO in listed.stdout
    assert token not in listed.stdout


def test_cli_refuses_without_the_action_token(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("EVALHOST_ACTION_TOKEN", raising=False)
    monkeypatch.setenv("EVALHOST_STATE_DIR", str(tmp_path))
    result = CliRunner().invoke(app, ["ingest-token", "--repo", REPO])
    assert result.exit_code != 0
    assert "EVALHOST_ACTION_TOKEN" in result.output


def test_deploy_files_check_health_and_contain_no_secrets() -> None:
    docker = (ROOT / "Dockerfile").read_text()
    fly = (ROOT / "fly.toml").read_text()
    assert "HEALTHCHECK" in docker
    assert "/health" in docker
    assert 'path = "/health"' in fly
    assert "evalhost_data" in fly
    assert "GITHUB_APP_PRIVATE_KEY" not in fly
    assert "sk_live" not in fly
    assert "sk_test" not in fly
