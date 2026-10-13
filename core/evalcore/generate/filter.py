"""Drop near-duplicate and low-quality generated cases."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence

from ..llm import LLMError, LLMUnavailableError, complete_json, embed, embedding_model
from ..models import Case
from ..textutil import content_tokens, cosine, coverage, idf_weights, tf_vector
from .docs import Doc
from .prompts import quality_messages
from .synth import run_sync

_AMBIGUOUS = frozenset({"it", "this", "they", "that"})
_SKIP_REFERENCE = frozenset({"out_of_scope", "seed"})


def dedup(
    cases: Sequence[Case],
    *,
    threshold: float = 0.9,
    embeddings: list[list[float]] | None = None,
) -> tuple[list[Case], list[tuple[Case, str]]]:
    """Drop later questions whose cosine similarity to an earlier one exceeds ``threshold``.

    Uses ``embeddings`` when provided, otherwise TF-IDF cosine over the question text.
    """
    if embeddings is not None and len(embeddings) != len(cases):
        raise ValueError(f"embeddings length {len(embeddings)} does not match {len(cases)} cases")
    kept: list[Case] = []
    dropped: list[tuple[Case, str]] = []
    kept_index: list[int] = []
    idf = None if embeddings is not None else idf_weights([case.input for case in cases])
    vectors = [tf_vector(case.input) for case in cases] if embeddings is None else []
    for index, case in enumerate(cases):
        duplicate_of: Case | None = None
        similarity = 0.0
        for previous in kept_index:
            if embeddings is not None:
                similarity = _vector_cosine(embeddings[index], embeddings[previous])
            else:
                similarity = cosine(vectors[index], vectors[previous], idf)
            if similarity > threshold:
                duplicate_of = cases[previous]
                break
        if duplicate_of is None:
            kept.append(case)
            kept_index.append(index)
        else:
            dropped.append((case, f"near-duplicate of {duplicate_of.id} ({similarity:.2f})"))
    return kept, dropped


async def embed_questions(cases: Sequence[Case]) -> list[list[float]] | None:
    """Embed question text, or return None when no embedding model is available."""
    if not cases:
        return []
    model = embedding_model()
    try:
        return await embed(model, [case.input for case in cases])
    except LLMUnavailableError:
        return None


def quality_filter(
    cases: Sequence[Case],
    docs_by_id: Mapping[str, Doc],
    *,
    synth_backend: str,
    model: str,
    cost_sink: list[float] | None = None,
) -> tuple[list[Case], list[tuple[Case, str]]]:
    """Drop questions that fail offline heuristics, or an LLM rubric when ``synth_backend`` is llm.

    Out-of-scope and seed cases skip the reference checks.
    """
    if synth_backend == "llm":
        llm_kept, llm_dropped, cost = run_sync(lambda: _quality_llm(list(cases), docs_by_id, model))
        if cost_sink is not None:
            cost_sink.append(cost)
        return llm_kept, llm_dropped
    kept: list[Case] = []
    dropped: list[tuple[Case, str]] = []
    for case in cases:
        reason = _offline_reason(case, docs_by_id)
        if reason is None:
            kept.append(case)
        else:
            dropped.append((case, reason))
    return kept, dropped


def _vector_cosine(left: Sequence[float], right: Sequence[float]) -> float:
    if len(left) != len(right) or not left:
        return 0.0
    dot = 0.0
    left_norm = 0.0
    right_norm = 0.0
    for x_val, y_val in zip(left, right, strict=True):
        dot += x_val * y_val
        left_norm += x_val * x_val
        right_norm += y_val * y_val
    if left_norm == 0.0 or right_norm == 0.0:
        return 0.0
    return dot / (math.sqrt(left_norm) * math.sqrt(right_norm))


def _leading_word(question: str) -> str:
    stripped = question.strip()
    token = ""
    for char in stripped:
        if char.isalpha():
            token += char
        elif token:
            break
    return token.lower()


def _offline_reason(case: Case, docs_by_id: Mapping[str, Doc]) -> str | None:
    question = case.input.strip()
    if not question.endswith("?"):
        return "question does not end with a question mark"
    if len(question.split()) < 4:
        return "question has fewer than 4 words"
    if _leading_word(question) in _AMBIGUOUS:
        return "question starts with an ambiguous pronoun"
    if case.origin in _SKIP_REFERENCE:
        return None
    reference = case.reference or ""
    ref_tokens = content_tokens(reference)
    if len(ref_tokens) < 3:
        return "reference has fewer than 3 content tokens"
    evidence = "\n".join(docs_by_id[source].text for source in case.sources if source in docs_by_id)
    if coverage(reference, evidence) < 0.6:
        return "reference coverage below 0.6"
    ref_set = set(ref_tokens)
    copied = len(ref_set & set(content_tokens(question))) / len(ref_set)
    if copied > 0.9:
        return "question copies more than 90% of the reference tokens"
    return None


def _as_bool(value: object) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"true", "yes", "1"}
    return False


async def _quality_llm(
    cases: list[Case], docs_by_id: Mapping[str, Doc], model: str
) -> tuple[list[Case], list[tuple[Case, str]], float]:
    kept: list[Case] = []
    dropped: list[tuple[Case, str]] = []
    cost = 0.0
    for case in cases:
        evidence = "\n".join(docs_by_id[source].text for source in case.sources if source in docs_by_id)
        try:
            data, result = await complete_json(
                model,
                quality_messages(
                    question=case.input,
                    reference=case.reference,
                    evidence=evidence,
                    origin=case.origin,
                ),
                max_tokens=200,
            )
        except LLMError as exc:
            dropped.append((case, f"quality check failed: {exc}"))
            continue
        cost += result.cost_usd
        reasons: list[str] = []
        if (
            case.origin not in _SKIP_REFERENCE
            and case.expect != "refuse"
            and not _as_bool(data.get("answerable"))
        ):
            reasons.append("not answerable from the cited chunk")
        if not _as_bool(data.get("unambiguous")):
            reasons.append("ambiguous")
        if not _as_bool(data.get("nontrivial")):
            reasons.append("trivial")
        if reasons:
            dropped.append((case, "; ".join(reasons)))
        else:
            kept.append(case)
    return kept, dropped, cost
