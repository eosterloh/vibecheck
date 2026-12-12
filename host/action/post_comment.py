"""Upsert a sticky evalbot scorecard comment on a GitHub pull request using stdlib only."""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

MARKER = "<!-- evalbot-scorecard -->"


def format_comment(scorecard_md: str) -> str:
    body = scorecard_md.strip()
    if MARKER in body:
        return body
    return f"{MARKER}\n{body}\n"


def _request(
    url: str,
    *,
    token: str,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
) -> Any:
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "vibecheck-action",
    }
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=20) as resp:
        raw = resp.read().decode("utf-8")
        return json.loads(raw) if raw else {}


def find_existing_comment_id(
    api_url: str,
    repo: str,
    pr_number: int,
    token: str,
    requester: Any = _request,
) -> int | None:
    url = f"{api_url.rstrip('/')}/repos/{repo}/issues/{pr_number}/comments?per_page=100"
    comments = requester(url, token=token, method="GET")
    if not isinstance(comments, list):
        return None
    for item in comments:
        if isinstance(item, dict) and MARKER in str(item.get("body") or ""):
            cid = item.get("id")
            if isinstance(cid, int):
                return cid
    return None


def upsert_pr_comment(
    *,
    api_url: str,
    repo: str,
    pr_number: int,
    token: str,
    scorecard_md: str,
    requester: Any = _request,
) -> str:
    body = format_comment(scorecard_md)
    existing = find_existing_comment_id(api_url, repo, pr_number, token, requester=requester)
    base = api_url.rstrip("/")
    if existing is not None:
        requester(
            f"{base}/repos/{repo}/issues/comments/{existing}",
            token=token,
            method="PATCH",
            payload={"body": body},
        )
        return f"updated:{existing}"
    created = requester(
        f"{base}/repos/{repo}/issues/{pr_number}/comments",
        token=token,
        method="POST",
        payload={"body": body},
    )
    cid = created.get("id") if isinstance(created, dict) else None
    return f"created:{cid}"


def main() -> int:
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    repo = os.environ.get("GITHUB_REPOSITORY", "").strip()
    pr_raw = os.environ.get("PR_NUMBER", "").strip()
    scorecard_path = os.environ.get("SCORECARD_PATH", "").strip()
    api_url = os.environ.get("GITHUB_API_URL", "https://api.github.com").strip()

    if not token or not repo or not pr_raw.isdigit() or not scorecard_path:
        return 0
    path = Path(scorecard_path)
    if not path.is_file():
        return 0
    try:
        status = upsert_pr_comment(
            api_url=api_url,
            repo=repo,
            pr_number=int(pr_raw),
            token=token,
            scorecard_md=path.read_text(encoding="utf-8"),
        )
        print(f"evalbot scorecard comment {status}")
    except urllib.error.HTTPError as exc:
        print(
            f"warning: could not post PR comment (HTTP {exc.code}); check pull-requests: write permission",
            file=sys.stderr,
        )
    except Exception as exc:
        print(f"warning: could not post PR comment ({exc.__class__.__name__})", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
