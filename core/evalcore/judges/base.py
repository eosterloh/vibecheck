from __future__ import annotations

from typing import Protocol, runtime_checkable

from ..models import Case, Response, Score


@runtime_checkable
class Judge(Protocol):
    """Pluggable scorer: same call shape for LLM judges, offline heuristics and deterministic checks.

    Returns None when the metric does not apply to the case (e.g. faithfulness on an out-of-scope case).
    """

    name: str
    version: str

    async def score(self, case: Case, resp: Response, *, k: int = 2) -> Score | None: ...
