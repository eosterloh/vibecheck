"""Fill CI metadata and POST an external-results file. Stdlib only, so a consumer runner needs no install."""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
from collections.abc import Mapping
from typing import Any


def prepare_document(doc: dict[str, Any], env: Mapping[str, str]) -> dict[str, Any]:
    """Overwrite repo, sha, pr, and role from the GitHub event. Keep the suite's metrics."""
    repo = env.get("REPO") or ""
    if not repo:
        raise ValueError("REPO is not set")
    sha = env.get("HEAD_SHA") or env.get("SHA") or ""
    if not sha:
        raise ValueError("SHA is not set")
    out = dict(doc)
    out["schema"] = out.get("schema") or "external-results/v1"
    out["repo"] = repo
    out["sha"] = sha
    pr = env.get("PR_NUMBER") or ""
    if pr.isdigit():
        out["pr"] = int(pr)
        out["role"] = "pr"
    else:
        out.pop("pr", None)
        out["role"] = "baseline"
        ref = env.get("REF") or ""
        if ref:
            out["ref"] = ref
    base = env.get("BASE_REF") or ""
    if base:
        out["base_ref"] = base
    if not out.get("run_id"):
        run_id = env.get("RUN_ID") or "run"
        out["run_id"] = f"{run_id}-{sha[:12]}"
    return out


def main() -> int:
    path = os.environ.get("RESULTS")
    if not path:
        sys.stderr.write("RESULTS is not set\n")
        return 1
    try:
        with open(path, encoding="utf-8") as handle:
            raw = json.load(handle)
    except (OSError, json.JSONDecodeError) as exc:
        sys.stderr.write(f"{exc}\n")
        return 1
    if not isinstance(raw, dict):
        sys.stderr.write("results file must be a JSON object\n")
        return 1
    try:
        doc = prepare_document(raw, os.environ)
    except ValueError as exc:
        sys.stderr.write(f"{exc}\n")
        return 1
    host = os.environ.get("HOST_URL", "").rstrip("/")
    token = os.environ.get("INGEST_TOKEN", "")
    if not host or not token:
        sys.stderr.write("HOST_URL and INGEST_TOKEN are required\n")
        return 1
    req = urllib.request.Request(
        host + "/ingest/results",
        data=json.dumps(doc).encode(),
        headers={
            "Content-Type": "application/json",
            "Authorization": "Bearer " + token,
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            payload = json.load(resp)
    except urllib.error.HTTPError as exc:
        sys.stderr.write(exc.read().decode()[:4000] + "\n")
        return 1
    except (urllib.error.URLError, json.JSONDecodeError, TimeoutError) as exc:
        sys.stderr.write(f"{exc}\n")
        return 1
    if not isinstance(payload, dict):
        sys.stderr.write("host returned a non-object\n")
        return 1
    text = payload.get("scorecard") or payload.get("summary") or json.dumps(payload)
    if not isinstance(text, str):
        text = json.dumps(payload)
    sys.stdout.write(text if text.endswith("\n") else text + "\n")
    if payload.get("role") == "baseline":
        return 0
    try:
        code = int(payload.get("exit_code") or 0)
    except (TypeError, ValueError):
        return 1
    if os.environ.get("FAIL_ON") == "warn" and payload.get("verdict") == "warn" and code == 0:
        return 2
    return code


if __name__ == "__main__":
    sys.exit(main())
