from __future__ import annotations

from typing import Any

from ..models import Case, Response, Score
from ..textutil import content_tokens, is_refusal, numbers
from .llm_judge import LLMJudge

_RECALL_BANDS = [(0.7, 5), (0.5, 4), (0.35, 3), (0.2, 2)]


def offline_correctness(answer: str, reference: str) -> tuple[int, str]:
    """Return a 1-5 rubric score from reference-token recall with exact-number checks."""
    if is_refusal(answer):
        return 1, "declined to answer"
    ref = set(content_tokens(reference))
    ans = set(content_tokens(answer))
    recall = len(ref & ans) / len(ref) if ref else 1.0
    rubric = next((s for t, s in _RECALL_BANDS if recall >= t), 1)
    why = f"{recall:.0%} of the reference's key terms present"
    ref_nums, ans_nums = numbers(reference), numbers(answer)
    missing = ref_nums - ans_nums
    if ref_nums and missing:
        if missing == ref_nums and ans_nums - ref_nums:
            return (
                1,
                f"contradicts the reference: {', '.join(sorted(ans_nums - ref_nums))} instead of {', '.join(sorted(missing))}",
            )
        cap = 2 if missing == ref_nums else 3
        if rubric > cap:
            rubric = cap
        why += f"; missing {', '.join(sorted(missing))}"
    return rubric, why


class CorrectnessJudge(LLMJudge):
    name = "correctness"
    prompt_name = "correctness"

    def applies(self, case: Case, resp: Response) -> bool:
        return case.expect == "answer" and bool(case.reference)

    def offline(self, case: Case, resp: Response) -> Score | None:
        rubric, why = offline_correctness(resp.answer, case.reference or "")
        return self._score((rubric - 1) / 4, f"{rubric}/5: {why}")

    def prompt_vars(self, case: Case, resp: Response) -> dict[str, str]:
        return {"question": case.input, "reference": case.reference or "", "answer": resp.answer}

    def parse(self, data: dict[str, Any], case: Case, resp: Response) -> tuple[float | None, str]:
        try:
            rubric = round(float(data.get("score", 1)))
        except (TypeError, ValueError):
            rubric = 1
        rubric = min(5, max(1, rubric))
        why = str(data.get("reasoning", "")).strip()
        missing = data.get("missing") or []
        if missing and isinstance(missing, list):
            why += " Missing: " + "; ".join(str(m) for m in missing[:3])
        return (rubric - 1) / 4, f"{rubric}/5: {why}".strip()
