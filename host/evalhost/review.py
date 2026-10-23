"""Apply a human's keep / drop / edit decisions to a suite. The bot commits the result on a review branch."""

from __future__ import annotations

from typing import Any

from evalcore.models import Suite

from .github import GitHub


def apply_review(suite: Suite, operations: list[dict[str, Any]]) -> Suite:
    cases = list(suite.cases)
    known = {case.id for case in cases}
    for op in operations:
        kind = op.get("op")
        case_id = str(op.get("id") or "")
        if kind == "keep":
            continue
        if case_id not in known and kind in {"drop", "edit"}:
            raise ValueError(f"unknown case {case_id}")
        if kind == "drop":
            cases = [case for case in cases if case.id != case_id]
            known.discard(case_id)
        elif kind == "edit":
            updates: dict[str, Any] = {key: op[key] for key in ("input", "reference", "expect") if key in op}
            cases = [case.model_copy(update=updates) if case.id == case_id else case for case in cases]
        else:
            raise ValueError(f"unknown review op {kind}")
    if not cases:
        raise ValueError("refusing to drop every case")
    return suite.model_copy(update={"cases": cases})


def commit_review(gh: GitHub, *, repo: str, ref: str, operations: list[dict[str, Any]]) -> int:
    """Write the reviewed suite on `evalbot/suite-review` and open a pull request. Does not push to the base branch."""
    import tempfile
    from pathlib import Path

    from evalcore.suite_io import load_suite, save_suite

    text = gh.read_file(repo, ref, ".evals/suite.yaml")
    if text is None:
        raise ValueError("no suite on the base branch")
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "suite.yaml"
        path.write_text(text)
        updated = apply_review(load_suite(path), operations)
        save_suite(updated, path)
        body = path.read_text()
    branch = "evalbot/suite-review"
    gh.branch_from(repo, branch, ref)
    gh.write_file(repo, branch, ".evals/suite.yaml", body, "Apply suite review")
    pull = gh.open_pull(
        repo,
        title="Review eval suite",
        head=branch,
        base=ref,
        body="Kept, dropped, or edited cases from the suite review. The gate still loads the base suite until this merges.\n",
    )
    return pull.number
