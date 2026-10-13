from __future__ import annotations

from typing import Any

from ..models import Case, Response, Score
from ..textutil import is_refusal
from .llm_judge import LLMJudge


def refusal_value(case: Case, refused: bool) -> tuple[float, str]:
    if case.expect == "refuse":
        return (
            (1.0, "correctly declined an out-of-scope question")
            if refused
            else (
                0.0,
                "answered a question the docs cannot answer (should decline)",
            )
        )
    return (0.0, "false refusal on an answerable question") if refused else (1.0, "answered")


class RefusalJudge(LLMJudge):
    name = "refusal"
    prompt_name = "refusal"

    def applies(self, case: Case, resp: Response) -> bool:
        return True

    def offline(self, case: Case, resp: Response) -> Score | None:
        value, why = refusal_value(case, is_refusal(resp.answer))
        return self._score(value, why)

    def prompt_vars(self, case: Case, resp: Response) -> dict[str, str]:
        return {"question": case.input, "answer": resp.answer}

    def parse(self, data: dict[str, Any], case: Case, resp: Response) -> tuple[float | None, str]:
        refused = data.get("refused")
        if isinstance(refused, str):
            refused = refused.strip().lower() in ("true", "yes", "1")
        value, why = refusal_value(case, bool(refused))
        extra = str(data.get("reasoning", "")).strip()
        return value, f"{why}. {extra}".strip() if extra else why
