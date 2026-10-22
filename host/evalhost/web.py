"""Webhook receiver. Signatures are required. The worker drains the queue in-process unless told not to."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Header, HTTPException, Request

from .billing import plan_from_event, verify_stripe_signature
from .config import NotConfigured, Settings
from .github import Hub, MemoryGitHub, RestHub, SingleHub
from .migrate import open_migration_pr
from .queue import JobQueue
from .review import apply_review, commit_review
from .service import Service
from .state import State


def verify_signature(body: bytes, secret: str, header: str | None) -> bool:
    if not header:
        return False
    digest = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(f"sha256={digest}", header)


async def _pump(worker: Service) -> None:
    while True:
        await worker.drain(limit=10)
        await asyncio.sleep(0.4)


def create_app(
    service: Service | None = None,
    settings: Settings | None = None,
    *,
    auto_drain: bool = False,
    start_worker: bool = False,
) -> FastAPI:
    cfg = settings or Settings.from_env()
    if service is None:
        state_dir = cfg.state_dir
        hub: Hub = RestHub(cfg) if cfg.app_id and cfg.private_key else SingleHub(MemoryGitHub())
        service = Service(
            hub,
            cfg,
            JobQueue(state_dir / "jobs.sqlite"),
            State(state_dir / "state.sqlite"),
        )

    @asynccontextmanager
    async def lifespan(_api: FastAPI) -> AsyncIterator[None]:
        task: asyncio.Task[None] | None = None
        if start_worker:
            task = asyncio.create_task(_pump(service))
        try:
            yield
        finally:
            if task is not None:
                task.cancel()

    api = FastAPI(title="eval host", lifespan=lifespan)
    api.state.service = service

    @api.post("/stripe/webhook")
    async def stripe_webhook(
        request: Request, stripe_signature: str | None = Header(default=None)
    ) -> dict[str, object]:
        secret = os.environ.get("STRIPE_WEBHOOK_SECRET")
        if not secret:
            raise HTTPException(
                503, "STRIPE_WEBHOOK_SECRET is not set. See SETUP.md. No charge was attempted."
            )
        body = await request.body()
        if not verify_stripe_signature(body, stripe_signature, secret):
            raise HTTPException(400, "bad signature")
        event = json.loads(body.decode() or "{}")
        chosen = plan_from_event(event)
        data = event.get("data") if isinstance(event, dict) else None
        obj = data.get("object") if isinstance(data, dict) else None
        metadata = obj.get("metadata") if isinstance(obj, dict) else None
        repo = metadata.get("repo") if isinstance(metadata, dict) else None
        if chosen and isinstance(repo, str):
            current = service.state.usage(repo)
            service.state.set_usage(repo, plan=chosen, pr_runs=current.pr_runs, spend_usd=current.spend_usd)
        return {"plan": chosen}

    @api.get("/health")
    async def health() -> dict[str, str]:
        return {"ok": "true"}

    @api.post("/webhook")
    async def webhook(
        request: Request,
        x_github_event: str = Header(default=""),
        x_hub_signature_256: str | None = Header(default=None),
    ) -> dict[str, Any]:
        body = await request.body()
        try:
            secret = cfg.require_webhook_secret()
        except NotConfigured as exc:
            raise HTTPException(503, str(exc)) from exc
        if not verify_signature(body, secret, x_hub_signature_256):
            raise HTTPException(401, "bad signature")
        payload = json.loads(body.decode() or "{}")
        jobs = service.enqueue_event(x_github_event, payload)
        if auto_drain:
            await service.drain()
        return {"enqueued": [job.id for job in jobs]}

    @api.post("/action/result")
    async def action_result(
        request: Request, x_eval_action_token: str | None = Header(default=None)
    ) -> dict[str, str]:
        try:
            expected = cfg.require_action_token()
        except NotConfigured as exc:
            raise HTTPException(503, str(exc)) from exc
        if not hmac.compare_digest(expected, x_eval_action_token or ""):
            raise HTTPException(401, "bad action token")
        payload = await request.json()
        service.queue.enqueue(
            "action_result",
            {
                "repo": payload["repo"],
                "pr": payload["pr"],
                "base_ref": payload.get("base_ref", "main"),
                "head_sha": payload["sha"],
                "run": payload["run"],
            },
        )
        if auto_drain:
            await service.drain()
        return {"ok": "true"}

    @api.post("/migrate")
    async def migrate(request: Request) -> dict[str, object]:
        body = await request.json()
        if not isinstance(body, dict):
            raise HTTPException(400, "expected an object")
        if body.get("api_key") or body.get("openai_api_key"):
            raise HTTPException(
                400,
                "Do not send an API key here. Run `evalbot import-openai` locally, or upload the export JSON. "
                "A key is used in that process only and is not stored.",
            )
        export = body.get("export")
        repo = body.get("repo")
        if not isinstance(export, (dict, list)) or not isinstance(repo, str):
            raise HTTPException(400, "repo and export are required")
        number = open_migration_pr(
            service.hub.bind(None), repo=repo, ref=str(body.get("ref") or "main"), bundle=export
        )
        return {"pr": number}

    @api.post("/suite/review")
    async def suite_review(request: Request) -> dict[str, object]:
        from evalcore.models import Suite

        body = await request.json()
        operations = list(body.get("operations") or [])
        repo = body.get("repo")
        if isinstance(repo, str):
            number = commit_review(
                service.hub.bind(None),
                repo=repo,
                ref=str(body.get("ref") or "main"),
                operations=operations,
            )
            return {"pr": number}
        suite = Suite.model_validate(body.get("suite"))
        updated = apply_review(suite, operations)
        return {"cases": [case.id for case in updated.cases]}

    @api.get("/api/setup")
    async def setup(repo: str | None = None) -> list[dict[str, object]]:
        return [item.__dict__ for item in service.state.events(repo)]

    @api.get("/api/inbox")
    async def inbox() -> list[dict[str, object]]:
        return [item.__dict__ for item in service.state.inbox()]

    @api.get("/api/runs")
    async def runs(repo: str | None = None) -> list[dict[str, object]]:
        return [item.__dict__ for item in service.state.runs(repo)]

    @api.get("/api/runs/{run_id}")
    async def one_run(run_id: int) -> dict[str, object]:
        record = service.state.run(run_id)
        if record is None:
            raise HTTPException(404, "no such run")
        return record.__dict__

    return api


app = create_app(start_worker=Settings.from_env().inline_worker)
