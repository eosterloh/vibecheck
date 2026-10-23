"""Apply a human's keep / drop / edit decisions to a suite. The bot commits the result; it does not invent cases here."""

from __future__ import annotations

from typing import Any

from evalcore.models import Suite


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
