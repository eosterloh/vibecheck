"""Turn an OpenAI eval export into a setup PR. An API key, if one is handed over, is not stored."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Any

from evalcore.importers.openai import import_file, write_outputs

from .github import GitHub

MIGRATE_BRANCH = "evalbot/migrate"
_SECRET_FIELDS = {"api_key", "openai_api_key", "token", "authorization"}


def _scrub(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _scrub(item) for key, item in value.items() if key not in _SECRET_FIELDS}
    if isinstance(value, list):
        return [_scrub(item) for item in value]
    return value


def open_migration_pr(gh: GitHub, *, repo: str, ref: str, bundle: dict[str, Any] | list[Any]) -> int:
    cleaned = _scrub(bundle)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        export_path = root / "export.json"
        export_path.write_text(json.dumps(cleaned))
        results = import_file(export_path, include_runs=False)
        if not results:
            raise RuntimeError("the export did not contain an eval")
        suite_path, report_path = write_outputs(results[0], root / "suite.yaml")
        suite_text = suite_path.read_text()
        report_text = report_path.read_text()
    if any(token in suite_text for token in ("sk-", "api_key")):
        raise RuntimeError("refusing to open a pull request that contains a secret")
    branch = MIGRATE_BRANCH
    gh.branch_from(repo, branch, ref)
    gh.write_file(repo, branch, ".evals/suite.yaml", suite_text, "Import eval suite")
    gh.write_file(repo, branch, ".evals/MIGRATION_REPORT.md", report_text, "Import migration report")
    pull = gh.open_pull(
        repo,
        title="Import an OpenAI eval",
        head=branch,
        base=ref,
        body=(
            "Converted an OpenAI eval export into a suite. "
            "If an API key was used to download it, that key was not written to this pull request or to disk.\n\n"
            "Review the suite, then merge. The setup agent can run a baseline on the next push.\n"
        ),
    )
    return pull.number
