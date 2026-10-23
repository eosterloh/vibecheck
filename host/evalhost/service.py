"""Turn webhook events into jobs, and jobs into setup or a gate check."""

from __future__ import annotations

import re
from typing import Any

from evalcore.models import GateResult, RunResult
from evalcore.report import headline, render_markdown
from evalcore.stats.jev import JevGate

from .billing import allow_pr_run, plan
from .config import NotConfigured, Settings
from .github import GitHub, GitHubError, Hub
from .ingest import (
    BASELINE_WINDOW,
    ExternalResults,
    annotate_directions,
    apply_hard_fails,
    gate_config,
    metric_names,
    no_baseline_gate,
    resolved_role,
    to_run,
    window_ref,
)
from .messages import scorecard_body
from .pr_flow import _case_detail, _publish, accept_run, load_uploaded_run, run_check
from .queue import Job, JobQueue
from .setup_agent import run_setup
from .state import State

_URL = re.compile(r"https?://\S+")
_CMD = re.compile(r"(?:^|\s)/(rerun|accept)\b")


def preview_url(payload: dict[str, Any]) -> str | None:
    deployment = payload.get("deployment") or {}
    status = payload.get("deployment_status") or {}
    if payload.get("action") == "deployment_status" or "deployment_status" in payload:
        if status.get("state") != "success":
            return None
        environment = str(status.get("environment_url") or status.get("target_url") or "")
        if environment.startswith("http"):
            return environment
    url = (
        deployment.get("payload", {}).get("web_url") if isinstance(deployment.get("payload"), dict) else None
    )
    if isinstance(url, str) and url.startswith("http"):
        return url
    return None


def jobs_for_event(event: str, payload: dict[str, Any]) -> list[dict[str, Any]]:
    repo = ((payload.get("repository") or {}).get("full_name")) or ""
    installation = (payload.get("installation") or {}).get("id")
    if event == "installation" and payload.get("action") == "created":
        repos = payload.get("repositories") or []
        return [
            {"kind": "setup", "repo": item.get("full_name"), "ref": "main", "installation_id": installation}
            for item in repos
            if item.get("full_name")
        ]
    if event == "pull_request" and payload.get("action") in {"opened", "synchronize", "reopened"}:
        pull = payload["pull_request"]
        if str(pull["head"]["ref"]) == "evalbot/setup":
            return []
        return [
            {
                "kind": "pull_request",
                "repo": repo,
                "pr": pull["number"],
                "base_ref": pull["base"]["ref"],
                "head_ref": pull["head"]["ref"],
                "head_sha": pull["head"]["sha"],
                "installation_id": installation,
            }
        ]
    if event == "issue_comment" and payload.get("action") == "created":
        body = str((payload.get("comment") or {}).get("body") or "")
        issue = payload.get("issue") or {}
        if "pull_request" not in issue:
            return []
        command = _CMD.search(body)
        url = _URL.search(body)
        if command is None and url is None:
            return []
        return [
            {
                "kind": "comment",
                "repo": repo,
                "pr": issue.get("number"),
                "command": command.group(1) if command else None,
                "url": url.group(0).rstrip(").,") if url else None,
                "installation_id": installation,
            }
        ]
    if event == "deployment_status":
        preview = preview_url(
            {"deployment_status": payload.get("deployment_status"), "action": "deployment_status"}
        )
        sha = (payload.get("deployment") or {}).get("sha")
        if not preview:
            return []
        return [
            {
                "kind": "preview",
                "repo": repo,
                "sha": sha,
                "target_url": preview,
                "ref": (payload.get("deployment") or {}).get("ref") or "main",
                "installation_id": installation,
            }
        ]
    return []


class Service:
    def __init__(self, hub: Hub, settings: Settings, queue: JobQueue, state: State) -> None:
        self.hub = hub
        self.settings = settings
        self.queue = queue
        self.state = state
        self.preview_urls: dict[str, str] = {}

    def _gh(self, payload: dict[str, Any]) -> GitHub:
        raw = payload.get("installation_id")
        installation = int(raw) if isinstance(raw, int) else None
        return self.hub.bind(installation)

    def enqueue_event(self, event: str, payload: dict[str, Any]) -> list[Job]:
        self._remember_installation(event, payload)
        jobs = []
        for spec in jobs_for_event(event, payload):
            kind = str(spec.pop("kind"))
            jobs.append(self.queue.enqueue(kind, spec))
        return jobs

    async def handle(self, job: Job) -> None:
        kind = job.kind
        payload = job.payload
        if kind == "setup":
            await self._setup(
                str(payload["repo"]),
                str(payload.get("ref") or "main"),
                payload.get("target_url"),
                installation_id=payload.get("installation_id")
                if isinstance(payload.get("installation_id"), int)
                else None,
            )
        elif kind == "preview":
            repo = str(payload["repo"])
            url = str(payload["target_url"])
            self.preview_urls[repo] = _with_path(url)
            await self._setup(
                repo,
                str(payload.get("ref") or "main"),
                self.preview_urls[repo],
                installation_id=payload.get("installation_id")
                if isinstance(payload.get("installation_id"), int)
                else None,
            )
        elif kind == "pull_request":
            await self._check(payload)
        elif kind == "comment":
            await self._comment(payload)
        elif kind == "action_result":
            await self._action(payload)
        else:
            raise RuntimeError(f"unknown job {kind}")

    async def drain(self, limit: int = 100) -> int:
        done = 0
        while done < limit:
            job = self.queue.claim()
            if job is None:
                break
            try:
                await self.handle(job)
            except Exception as exc:
                self.queue.fail(job.id, f"{type(exc).__name__}: {exc}")
            else:
                self.queue.finish(job.id)
            done += 1
        return done

    async def _setup(
        self, repo: str, ref: str, target_url: str | None, *, installation_id: int | None = None
    ) -> None:
        await run_setup(
            self._gh({"installation_id": installation_id}),
            self.state,
            repo=repo,
            ref=ref,
            target_url=target_url if isinstance(target_url, str) else None,
            allow_private=self.settings.allow_private,
        )

    async def _check(self, payload: dict[str, Any], *, uploaded: RunResult | None = None) -> None:
        repo = str(payload["repo"])
        pr = int(payload["pr"])
        sha = str(payload.get("head_sha") or "")
        gh = self._gh(payload)
        reason = allow_pr_run(self.state.usage(repo))
        if reason:
            gh.upsert_comment(repo, pr, f"<!-- evalbot-scorecard -->\n{reason}\n", marker="evalbot-scorecard")
            if sha:
                gh.upsert_check(
                    repo,
                    sha,
                    status="completed",
                    conclusion="failure",
                    title="Plan limit",
                    summary=reason,
                )
            return
        url = payload.get("target_url") or self.preview_urls.get(repo)
        usage = self.state.usage(repo)
        chosen = plan(usage.plan if usage.plan in {"free", "team", "scale"} else "free")
        gate = await run_check(
            gh,
            self.state,
            repo=repo,
            pr=pr,
            base_ref=str(payload.get("base_ref") or "main"),
            head_sha=sha,
            target_url=str(url) if url else None,
            allow_private=self.settings.allow_private,
            uploaded_run=uploaded,
            budget_remaining=chosen.budget_usd - usage.spend_usd,
        )
        if gate is not None:
            self.state.record_usage(repo, gate.cost_usd)

    async def _comment(self, payload: dict[str, Any]) -> None:
        repo = str(payload["repo"])
        pr = int(payload["pr"])
        command = payload.get("command")
        url = payload.get("url")
        gh = self._gh(payload)
        if isinstance(url, str):
            self.preview_urls[repo] = url
            pull = gh.pull(repo, pr)
            if not gh.read_file(repo, pull.base, ".evals/suite.yaml"):
                await self._setup(
                    repo,
                    pull.base,
                    url,
                    installation_id=payload.get("installation_id")
                    if isinstance(payload.get("installation_id"), int)
                    else None,
                )
                return
        if command == "rerun":
            pull = gh.pull(repo, pr)
            await self._check(
                {
                    "repo": repo,
                    "pr": pr,
                    "base_ref": pull.base,
                    "head_sha": pull.head_sha,
                    "target_url": self.preview_urls.get(repo),
                    "installation_id": payload.get("installation_id"),
                }
            )
        elif command == "accept":
            pull = gh.pull(repo, pr)
            text = self.state.latest_run_payload(repo, pr)
            if text is None:
                return
            run = RunResult.model_validate_json(text)
            accept_run(gh, repo=repo, base_ref=pull.base, run=run)

    async def _action(self, payload: dict[str, Any]) -> None:
        run_payload = payload["run"]
        if not isinstance(run_payload, dict):
            raise RuntimeError("action result is missing the run object")
        run = load_uploaded_run(run_payload)
        await self._check(payload, uploaded=run)

    def _remember_installation(self, event: str, payload: dict[str, Any]) -> None:
        installation = payload.get("installation")
        if not isinstance(installation, dict) or not isinstance(installation.get("id"), int):
            return
        inst = installation["id"]
        repos: list[str] = []
        repository = payload.get("repository")
        if isinstance(repository, dict) and isinstance(repository.get("full_name"), str):
            repos.append(repository["full_name"])
        if event == "installation":
            for item in payload.get("repositories") or []:
                if isinstance(item, dict) and isinstance(item.get("full_name"), str):
                    repos.append(item["full_name"])
        for repo in repos:
            self.state.set_installation(repo, inst)

    def ingest(self, doc: ExternalResults) -> dict[str, object]:
        """Gate one external-results document. Baseline runs are stored; PR runs are scored."""
        run = to_run(doc)
        ref = window_ref(doc)
        if resolved_role(doc) == "baseline":
            stored = self.state.save_external_baseline(
                doc.repo,
                doc.suite,
                ref,
                doc.run_id,
                doc.sha,
                run.model_dump_json(),
                keep=BASELINE_WINDOW,
            )
            return {
                "ok": True,
                "role": "baseline",
                "baseline_runs": stored,
                "window": BASELINE_WINDOW,
                "suite": doc.suite,
                "base_ref": ref,
            }
        pr = doc.pr
        if pr is None:
            raise RuntimeError("pr role is missing a pull request number")
        reason = allow_pr_run(self.state.usage(doc.repo))
        if reason:
            posted, post_error = self._post_limit(doc.repo, pr, doc.sha, reason)
            body: dict[str, object] = {
                "ok": True,
                "role": "pr",
                "verdict": "fail",
                "infra": False,
                "exit_code": 1,
                "summary": reason,
                "scorecard": reason,
                "posted": posted,
            }
            if post_error:
                body["post_error"] = post_error
            return body
        payloads = self.state.external_baseline_payloads(doc.repo, doc.suite, ref)
        baselines = [RunResult.model_validate_json(item) for item in payloads]
        if not baselines:
            gate: GateResult = no_baseline_gate(doc, ref)
        else:
            cfg = gate_config(doc)
            gate = JevGate().decide(baselines, [run], cfg, metrics=metric_names(doc))
            gate = annotate_directions(gate, doc)
        gate = apply_hard_fails(gate, doc, run)
        posted, post_error, markdown = self._publish_gate(doc.repo, pr, doc.sha, gate, run)
        if self.state.claim_ingest(doc.repo, pr, doc.run_id):
            self.state.record_usage(doc.repo, 0.0)
        body = {
            "ok": True,
            "role": "pr",
            "verdict": gate.verdict,
            "infra": gate.infra,
            "exit_code": gate.exit_code("fail"),
            "summary": headline(gate),
            "scorecard": markdown,
            "posted": posted,
        }
        if post_error:
            body["post_error"] = post_error
        return body

    def _post_limit(self, repo: str, pr: int, sha: str, reason: str) -> tuple[bool, str]:
        try:
            gh = self.hub.bind(self.state.installation_id(repo))
            gh.upsert_comment(repo, pr, scorecard_body(reason), marker="evalbot-scorecard")
            if sha:
                gh.upsert_check(
                    repo,
                    sha,
                    status="completed",
                    conclusion="failure",
                    title="Plan limit",
                    summary=reason,
                )
        except (NotConfigured, GitHubError) as exc:
            return False, f"{type(exc).__name__}: {exc}"
        return True, ""

    def _publish_gate(
        self, repo: str, pr: int, sha: str, gate: GateResult, run: RunResult
    ) -> tuple[bool, str, str]:
        markdown = render_markdown(gate, pr=[run])
        try:
            gh = self.hub.bind(self.state.installation_id(repo))
            _publish(gh, self.state, repo, pr, sha, gate, [run])
        except (NotConfigured, GitHubError) as exc:
            self.state.add_run(
                repo, pr, sha, gate.verdict, gate.infra, headline(gate), markdown, _case_detail([run])
            )
            self.state.save_latest_run(repo, pr, run.model_dump_json())
            return False, f"{type(exc).__name__}: {exc}", markdown
        return True, "", markdown


def _with_path(url: str) -> str:
    if url.rstrip("/").endswith("/ask"):
        return url
    return url.rstrip("/") + "/ask"
