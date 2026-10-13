from __future__ import annotations

import re
from typing import Any

from ..models import Case, Response, Score
from ..textutil import content_tokens, coverage, is_refusal, numbers, sentences
from .llm_judge import LLMJudge, format_contexts

_LEAD_IN = re.compile(
    r"^(according to (the )?(docs|documentation|context)|based on (the )?(docs|documentation|context)|"
    r"per the (docs|documentation)|the (docs|documentation) (say|says|state|states)( that)?)[,:]?\s*",
    re.I,
)

CLAIM_COVERAGE = 0.7
SENTENCE_COVERAGE = 0.5


def split_claims(answer: str) -> list[str]:
    claims = []
    for s in sentences(answer):
        s = _LEAD_IN.sub("", s).strip()
        if len(content_tokens(s)) >= 2:
            claims.append(s)
    return claims


def claim_supported(claim: str, context_text: str, context_sentences: list[str]) -> tuple[bool, str]:
    missing_nums = numbers(claim) - numbers(context_text)
    if missing_nums:
        return False, f"number(s) {', '.join(sorted(missing_nums))} not in context"
    total = coverage(claim, context_text)
    best = max((coverage(claim, s) for s in context_sentences), default=0.0)
    if total >= CLAIM_COVERAGE and best >= SENTENCE_COVERAGE:
        return True, ""
    return False, f"only {total:.0%} of its terms appear in the context"


def offline_faithfulness(answer: str, contexts: list[str]) -> tuple[float, str]:
    if is_refusal(answer):
        return 1.0, "declined to answer; no factual claims"
    claims = split_claims(answer)
    if not claims:
        return 1.0, "no factual claims"
    ctx_text = "\n".join(contexts)
    ctx_sents = [s for c in contexts for s in sentences(c)]
    unsupported = []
    for claim in claims:
        ok, why = claim_supported(claim, ctx_text, ctx_sents)
        if not ok:
            unsupported.append(f"'{claim[:90]}' ({why})")
    value = 1 - len(unsupported) / len(claims)
    if not unsupported:
        return value, f"all {len(claims)} claims supported by the context"
    return value, f"{len(unsupported)}/{len(claims)} claims unsupported: " + "; ".join(unsupported[:3])


class FaithfulnessJudge(LLMJudge):
    name = "faithfulness"
    prompt_name = "faithfulness"

    def applies(self, case: Case, resp: Response) -> bool:
        return resp.contexts is not None or resp.error is not None

    def offline(self, case: Case, resp: Response) -> Score | None:
        value, why = offline_faithfulness(resp.answer, [c.text for c in resp.contexts or []])
        return self._score(value, why)

    def prompt_vars(self, case: Case, resp: Response) -> dict[str, str]:
        return {"question": case.input, "contexts": format_contexts(resp), "answer": resp.answer}

    def parse(self, data: dict[str, Any], case: Case, resp: Response) -> tuple[float | None, str]:
        claims = data.get("claims") or []
        if not isinstance(claims, list) or not claims:
            return 1.0, "no factual claims"
        verdicts = [str(c.get("verdict", "")).lower() for c in claims if isinstance(c, dict)]
        supported = sum(1 for v in verdicts if v == "supported")
        bad = [
            str(c.get("claim", ""))[:90]
            for c in claims
            if isinstance(c, dict) and c.get("verdict") != "supported"
        ]
        why = f"{supported}/{len(verdicts)} claims supported"
        if bad:
            why += "; unsupported: " + "; ".join(f"'{b}'" for b in bad[:3])
        return supported / max(len(verdicts), 1), why
