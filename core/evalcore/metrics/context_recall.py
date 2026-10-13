"""Context recall: did the retriever return what the reference answer needs? Deterministic, no LLM."""

from __future__ import annotations

import re

from ..models import Case, Response, Score
from ..textutil import coverage, sentences

ATTRIBUTION_COVERAGE = 0.6
_RANGE = re.compile(r"^(?P<path>[^#]+)(?:#L(?P<a>\d+)(?:-L(?P<b>\d+))?)?$")


def _parse_source(s: str) -> tuple[str, int | None, int | None]:
    m = _RANGE.match(s.strip())
    if not m:
        return s.strip(), None, None
    a = int(m.group("a")) if m.group("a") else None
    b = int(m.group("b")) if m.group("b") else a
    return m.group("path").lstrip("./"), a, b


def source_matches(source: str, context_id: str) -> bool:
    sp, sa, sb = _parse_source(source)
    cp, ca, cb = _parse_source(context_id)
    if not (sp == cp or sp.endswith("/" + cp) or cp.endswith("/" + sp)):
        return False
    if sa is None or ca is None or sb is None or cb is None:
        return True
    return sa <= cb and ca <= sb


def recall_by_reference(reference: str, contexts: list[str]) -> tuple[float, str]:
    sents = sentences(reference) or [reference]
    text = "\n".join(contexts)
    hit = [s for s in sents if coverage(s, text) >= ATTRIBUTION_COVERAGE]
    value = len(hit) / len(sents)
    return value, f"{len(hit)}/{len(sents)} reference sentence(s) attributable to the returned contexts"


def recall_by_ids(sources: list[str], context_ids: list[str]) -> tuple[float, str]:
    found = [s for s in sources if any(source_matches(s, cid) for cid in context_ids)]
    missing = [s for s in sources if s not in found]
    why = f"{len(found)}/{len(sources)} source chunk(s) retrieved"
    if missing:
        why += "; missing " + ", ".join(missing[:3])
    return len(found) / len(sources), why


class ContextRecallJudge:
    name = "context_recall"
    version = "v1"

    async def score(self, case: Case, resp: Response, *, k: int = 2) -> Score | None:
        if case.expect != "answer" or not (case.reference or case.sources):
            return None
        if resp.error:
            return Score(value=0.0, samples=[0.0], reasoning=f"target error: {resp.error}")
        if resp.contexts is None:
            return None
        if case.reference:
            value, why = recall_by_reference(case.reference, [c.text for c in resp.contexts])
        else:
            ids = [c.id for c in resp.contexts if c.id]
            if not ids:
                return None
            value, why = recall_by_ids(case.sources, ids)
        return Score(value=value, samples=[value], reasoning=why)
