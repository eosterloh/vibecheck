"""Suggest new cases when a pull request changes documentation. Suggestions do not change the verdict."""

from __future__ import annotations

import random

from evalcore.generate.docs import Doc
from evalcore.generate.synth import OfflineSynth
from evalcore.models import Case


def new_doc_paths(base: dict[str, str], head: dict[str, str]) -> list[str]:
    changed = []
    for path, text in sorted(head.items()):
        if not path.endswith((".md", ".mdx", ".txt")):
            continue
        if path.split("/")[-1].upper().startswith("README"):
            continue
        if base.get(path) != text:
            changed.append(path)
    return changed


def propose_cases(docs: list[Doc], n: int = 3) -> list[Case]:
    if not docs or n <= 0:
        return []
    return OfflineSynth().synthesize(docs, n, random.Random(0))


def proposal_comment(cases: list[Case]) -> str:
    lines = [
        "<!-- evalbot-proposals -->",
        "Docs changed in this pull request. These cases are proposals only. They do not change the gate.",
        "",
    ]
    for case in cases:
        lines.append(f"- `{case.id}`: {case.input}")
    if not cases:
        lines.append("No new question could be written from the changed docs.")
    return "\n".join(lines) + "\n"
