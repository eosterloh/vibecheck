from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any


def _load_module() -> Any:
    path = Path(__file__).resolve().parents[1] / "action" / "post_comment.py"
    spec = importlib.util.spec_from_file_location("action_post_comment", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_format_comment_adds_marker_once() -> None:
    mod = _load_module()
    body = mod.format_comment("## evalbot: PASS")
    assert body.startswith(mod.MARKER)
    assert mod.format_comment(body).count(mod.MARKER) == 1


def test_upsert_creates_when_absent_and_updates_when_present() -> None:
    mod = _load_module()
    calls: list[tuple[str, str, dict[str, Any] | None]] = []

    def fake_create(
        url: str, *, token: str, method: str = "GET", payload: dict[str, Any] | None = None
    ) -> Any:
        assert token == "tok"
        calls.append((method, url, payload))
        if method == "GET":
            return [{"id": 10, "body": "unrelated comment"}]
        return {"id": 42}

    created = mod.upsert_pr_comment(
        api_url="https://api.github.com",
        repo="acme/bot",
        pr_number=7,
        token="tok",
        scorecard_md="## evalbot: PASS",
        requester=fake_create,
    )
    assert created == "created:42"
    assert calls[1][0] == "POST"
    assert calls[1][1].endswith("/repos/acme/bot/issues/7/comments")

    calls.clear()

    def fake_update(
        url: str, *, token: str, method: str = "GET", payload: dict[str, Any] | None = None
    ) -> Any:
        calls.append((method, url, payload))
        if method == "GET":
            return [{"id": 99, "body": f"{mod.MARKER}\nold scorecard"}]
        return {"id": 99}

    updated = mod.upsert_pr_comment(
        api_url="https://api.github.com",
        repo="acme/bot",
        pr_number=7,
        token="tok",
        scorecard_md="## evalbot: FAIL",
        requester=fake_update,
    )
    assert updated == "updated:99"
    assert calls[1][0] == "PATCH"
    assert calls[1][1].endswith("/repos/acme/bot/issues/comments/99")
