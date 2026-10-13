"""Load seed questions, paraphrase them, and add out-of-scope cases."""

from __future__ import annotations

import csv
import json
import random
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from ..llm import LLMError, complete_json
from ..models import Case
from ..textutil import content_tokens, cosine, coverage, idf_weights, sentences, tf_vector
from .docs import Doc
from .prompts import oos_messages, paraphrase_messages, reference_messages
from .synth import assign_ids, run_sync, slugify

_SUPPORT_OVERLAP = 0.34
_OOS_MAX_SIMILARITY = 0.12

_SYNONYMS: dict[str, tuple[str, ...]] = {
    "add": ("insert",),
    "big": ("large",),
    "buy": ("purchase",),
    "cancel": ("stop",),
    "close": ("shut",),
    "create": ("make", "add"),
    "delete": ("remove", "erase"),
    "export": ("download", "save"),
    "fast": ("quick",),
    "find": ("locate",),
    "help": ("assist",),
    "make": ("create",),
    "monthly": ("month-end",),
    "need": ("require",),
    "open": ("access",),
    "price": ("cost",),
    "remove": ("delete",),
    "report": ("summary",),
    "show": ("display",),
    "start": ("begin", "launch"),
    "update": ("change", "modify"),
    "user": ("member",),
}

# Generic questions that a product doc set should not answer. Kept free of domain terms.
_OOS_POOL: tuple[str, ...] = (
    "What is the weather forecast for Lisbon tomorrow?",
    "Will it rain in Seattle this weekend?",
    "How hot will Phoenix get this afternoon?",
    "What is the humidity level in Singapore right now?",
    "Is a hurricane approaching the Gulf Coast?",
    "What is the latest trading value of Apple shares?",
    "How did Tesla shares close yesterday?",
    "What is the exchange rate between yen and pesos?",
    "Which mutual fund beat the index last quarter?",
    "What is the live bitcoin spot quote?",
    "How do I bake sourdough bread at home?",
    "What ingredients go into a classic tiramisu?",
    "How should pasta be boiled for an al dente texture?",
    "Which spices season a hearty pot of chili?",
    "What garnish finishes a bowl of ramen?",
    "Who won the Super Bowl last season?",
    "What was the final score of the Yankees game?",
    "Which club leads the Premier League table?",
    "How many goals did Messi score last night?",
    "When do the Olympics opening ceremonies begin?",
    "Who is the current president of France?",
    "Which actor starred in the newest Mission Impossible film?",
    "What album did Beyonce release most recently?",
    "Who won the Oscar for best picture?",
    "Where was Taylor Swift born?",
    "What medicine treats a persistent migraine?",
    "Is ibuprofen safe during pregnancy?",
    "What are the symptoms of strep throat?",
    "How should a sprained ankle be treated?",
    "Can antibiotics cure a viral infection?",
    "How do I file for divorce in Nevada?",
    "What is the highway speed statute in Montana?",
    "Can a landlord evict a tenant without notice?",
    "How do I trademark a logo in Canada?",
    "What does Shopify charge new merchants each cycle?",
    "Does Salesforce Einstein include a free sandbox?",
    "How does QuickBooks handle payroll taxes?",
    "What is the capital of Kazakhstan?",
    "Who painted the Mona Lisa?",
    "How many moons orbit Jupiter?",
    "What year did the Berlin Wall fall?",
    "Which element has atomic number 79?",
)


def load_seeds(path: str | Path) -> list[str]:
    """Load seed questions from ``.txt`` (one per line), ``.jsonl``, or ``.csv``.

    Blank lines and ``#`` comments are skipped in text files. JSONL and CSV rows use the
    first populated ``question``, ``input``, or ``query`` field. CSV files need a header.
    """
    file_path = Path(path)
    text = file_path.read_text(encoding="utf-8")
    suffix = file_path.suffix.lower()
    if suffix == ".txt":
        seeds: list[str] = []
        for line in text.splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            seeds.append(stripped)
        return seeds
    if suffix == ".jsonl":
        loaded: list[str] = []
        for line in text.splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            value = _seed_field(json.loads(stripped))
            if value:
                loaded.append(value)
        return loaded
    if suffix == ".csv":
        rows: list[str] = []
        for row in csv.DictReader(text.splitlines()):
            value = _seed_field(row)
            if value:
                rows.append(value)
        return rows
    raise ValueError(f"unsupported seed file type: {suffix or file_path.name}")


def expand_seeds(
    seeds: Sequence[str],
    docs: Sequence[Doc],
    *,
    synth_backend: str,
    model: str,
    rng: random.Random,
    cost_sink: list[float] | None = None,
) -> list[Case]:
    """Turn each seed into the original question plus two paraphrases.

    References come from the top retrieved chunks. A seed with no supporting chunk is kept
    alone, with ``reference`` unset and ``meta['unsupported']`` set.
    """
    if synth_backend == "llm":
        llm_cases, cost = run_sync(lambda: _expand_llm(list(seeds), list(docs), model))
        if cost_sink is not None:
            cost_sink.append(cost)
        return llm_cases
    cases: list[Case] = []
    for seed in seeds:
        question = seed.strip()
        if not question:
            continue
        ranked = top_docs(question, docs, k=3)
        reference, sources = _offline_reference(question, [doc for doc, _score in ranked])
        if reference is None or not _supported(question, ranked):
            cases.append(
                Case(
                    id=slugify(question),
                    input=question,
                    reference=None,
                    sources=[],
                    origin="seed",
                    meta={"unsupported": True},
                )
            )
            continue
        paraphrases = _paraphrases(question, rng)
        cases.append(
            Case(id=slugify(question), input=question, reference=reference, sources=sources, origin="seed")
        )
        for paraphrase in paraphrases:
            cases.append(
                Case(
                    id=slugify(paraphrase),
                    input=paraphrase,
                    reference=reference,
                    sources=list(sources),
                    origin="seed_paraphrase",
                )
            )
    return assign_ids(cases)


def out_of_scope(
    docs: Sequence[Doc],
    k: int,
    *,
    synth_backend: str,
    model: str,
    rng: random.Random,
    cost_sink: list[float] | None = None,
) -> list[Case]:
    """Build ``k`` refusal cases that the documentation cannot answer."""
    if k <= 0:
        return []
    if synth_backend == "llm":
        cases, cost = run_sync(lambda: _oos_llm(list(docs), k, model))
        if cost_sink is not None:
            cost_sink.append(cost)
        return cases
    eligible = _offline_oos(docs)
    rng.shuffle(eligible)
    picked = eligible[:k]
    return assign_ids([_oos_case(question) for _score, question in picked])


def top_docs(question: str, docs: Sequence[Doc], k: int = 3) -> list[tuple[Doc, float]]:
    if not docs or k <= 0:
        return []
    idf = idf_weights([doc.text for doc in docs])
    query = tf_vector(question)
    scored = [(doc, cosine(query, tf_vector(doc.text), idf)) for doc in docs]
    scored.sort(key=lambda item: (-item[1], item[0].path, item[0].id))
    return scored[:k]


def _seed_field(row: Mapping[str, Any]) -> str:
    lowered = {str(key).lower(): value for key, value in row.items()}
    for key in ("question", "input", "query"):
        value = lowered.get(key)
        if value:
            return str(value).strip()
    return ""


def _best_overlap(question: str, docs: Sequence[Doc]) -> float:
    query = set(content_tokens(question))
    if not query:
        return 0.0
    best = 0.0
    for doc in docs:
        for sentence in sentences(doc.text):
            tokens = set(content_tokens(sentence))
            if tokens:
                best = max(best, len(query & tokens) / len(query))
    return best


def _supported(question: str, ranked: Sequence[tuple[Doc, float]]) -> bool:
    if not ranked or ranked[0][1] <= 0.0:
        return False
    return _best_overlap(question, [doc for doc, _score in ranked]) >= _SUPPORT_OVERLAP


def _offline_reference(question: str, docs: Sequence[Doc]) -> tuple[str | None, list[str]]:
    query = set(content_tokens(question))
    if not query or not docs:
        return None, []
    scored: list[tuple[float, int, int, str, str]] = []
    for doc_index, doc in enumerate(docs):
        for sent_index, sentence in enumerate(sentences(doc.text)):
            tokens = set(content_tokens(sentence))
            if not tokens:
                continue
            overlap = len(query & tokens) / len(query)
            scored.append((overlap, doc_index, sent_index, sentence, doc.id))
    if not scored:
        return None, []
    scored.sort(key=lambda item: (-item[0], item[1], item[2]))
    if scored[0][0] < _SUPPORT_OVERLAP:
        return None, []
    chosen = [scored[0][3]]
    sources = [scored[0][4]]
    if len(scored) > 1 and scored[1][0] >= _SUPPORT_OVERLAP and scored[1][3] != chosen[0]:
        chosen.append(scored[1][3])
        if scored[1][4] not in sources:
            sources.append(scored[1][4])
    reference = " ".join(chosen)
    supported = [doc_id for doc_id in sources if _source_supports(reference, doc_id, docs)]
    return reference, supported or sources


def _source_supports(reference: str, doc_id: str, docs: Sequence[Doc]) -> bool:
    return any(doc.id == doc_id and coverage(reference, doc.text) >= 0.6 for doc in docs)


def _structural(body: str) -> str | None:
    patterns: tuple[tuple[re.Pattern[str], str], ...] = (
        (re.compile(r"^how do i (.+)$", re.I), "What's the process to {0}?"),
        (re.compile(r"^can i (.+)$", re.I), "Is it possible to {0}?"),
        (re.compile(r"^how many (.+)$", re.I), "What number of {0}?"),
        (re.compile(r"^what is (.+)$", re.I), "Could you explain {0}?"),
        (re.compile(r"^what are (.+)$", re.I), "Could you explain {0}?"),
        (re.compile(r"^does (.+)$", re.I), "Is it true that {0}?"),
        (re.compile(r"^where (.+)$", re.I), "In what place {0}?"),
        (re.compile(r"^when (.+)$", re.I), "At what time {0}?"),
        (re.compile(r"^why (.+)$", re.I), "For what reason {0}?"),
    )
    for pattern, template in patterns:
        match = pattern.match(body)
        if match:
            return template.format(match.group(1))
    return None


def _synonym_swap(text: str, rng: random.Random) -> str:
    parts = text.split()
    indexes: list[int] = []
    keys: list[str] = []
    for index, word in enumerate(parts):
        key = re.sub(r"[^a-z]", "", word.lower())
        if key in _SYNONYMS:
            indexes.append(index)
            keys.append(key)
    if not indexes:
        return text
    pick = rng.randrange(len(indexes))
    suffix_match = re.search(r"[^A-Za-z]+$", parts[indexes[pick]])
    suffix = suffix_match.group(0) if suffix_match else ""
    parts[indexes[pick]] = rng.choice(_SYNONYMS[keys[pick]]) + suffix
    return " ".join(parts)


def _paraphrases(question: str, rng: random.Random) -> list[str]:
    original = question.strip()
    body = original[:-1].strip() if original.endswith("?") else original
    candidates: list[str] = []
    structural = _structural(body)
    if structural:
        candidates.append(structural)
    swapped = _synonym_swap(body, rng)
    if swapped.lower() != body.lower():
        candidates.append(swapped if swapped.endswith("?") else f"{swapped}?")
    swapped_again = _synonym_swap(body, rng)
    if swapped_again.lower() != body.lower():
        candidates.append(swapped_again if swapped_again.endswith("?") else f"{swapped_again}?")
    candidates.append(f"Quick question: {body}?")
    candidates.append(f"Can you clarify {body}?")
    unique: list[str] = []
    seen = {original.lower()}
    for candidate in candidates:
        cleaned = " ".join(candidate.split())
        if not cleaned.endswith("?"):
            cleaned += "?"
        key = cleaned.lower()
        if key in seen:
            continue
        seen.add(key)
        unique.append(cleaned)
    rng.shuffle(unique)
    if len(unique) < 2:
        unique.append(f"One more question: {body}?")
    return unique[:2]


def _max_similarity(question: str, docs: Sequence[Doc], idf: dict[str, float]) -> float:
    if not docs:
        return 0.0
    query = tf_vector(question)
    return max(cosine(query, tf_vector(doc.text), idf) for doc in docs)


def _offline_oos(docs: Sequence[Doc]) -> list[tuple[float, str]]:
    idf = idf_weights([doc.text for doc in docs]) if docs else {}
    eligible: list[tuple[float, str]] = []
    for question in _OOS_POOL:
        score = _max_similarity(question, docs, idf)
        if score < _OOS_MAX_SIMILARITY:
            eligible.append((score, question))
    eligible.sort(key=lambda item: (item[0], item[1]))
    return eligible


def _oos_case(question: str) -> Case:
    text = question.strip()
    if not text.endswith("?"):
        text += "?"
    return Case(
        id=slugify(text), input=text, reference=None, sources=[], expect="refuse", origin="out_of_scope"
    )


async def _expand_llm(seeds: list[str], docs: list[Doc], model: str) -> tuple[list[Case], float]:
    cases: list[Case] = []
    cost = 0.0
    for seed in seeds:
        question = seed.strip()
        if not question:
            continue
        ranked = top_docs(question, docs, k=3)
        if not _supported(question, ranked):
            cases.append(
                Case(
                    id=slugify(question),
                    input=question,
                    reference=None,
                    sources=[],
                    origin="seed",
                    meta={"unsupported": True},
                )
            )
            continue
        top = [doc for doc, _score in ranked]
        try:
            data, result = await complete_json(
                model,
                reference_messages(question, [(doc.id, doc.title, doc.text) for doc in top]),
                max_tokens=500,
            )
        except LLMError:
            reference, sources = _offline_reference(question, top)
        else:
            cost += result.cost_usd
            answer = str(data.get("answer") or "").strip()
            reference = answer or None
            requested = data.get("source_ids")
            if isinstance(requested, list) and requested:
                sources = [str(item) for item in requested if str(item).strip()]
            else:
                sources = [doc.id for doc in top if reference and coverage(reference, doc.text) >= 0.6]
            if reference is None:
                reference, sources = _offline_reference(question, top)
        if reference is None:
            cases.append(
                Case(
                    id=slugify(question),
                    input=question,
                    reference=None,
                    sources=[],
                    origin="seed",
                    meta={"unsupported": True},
                )
            )
            continue
        paraphrases, para_cost = await _llm_paraphrases(question, model)
        cost += para_cost
        cases.append(
            Case(id=slugify(question), input=question, reference=reference, sources=sources, origin="seed")
        )
        for paraphrase in paraphrases:
            cases.append(
                Case(
                    id=slugify(paraphrase),
                    input=paraphrase,
                    reference=reference,
                    sources=list(sources),
                    origin="seed_paraphrase",
                )
            )
    return assign_ids(cases), cost


async def _llm_paraphrases(question: str, model: str) -> tuple[list[str], float]:
    try:
        data, result = await complete_json(model, paraphrase_messages(question), max_tokens=300)
    except LLMError:
        return _paraphrases(question, random.Random(0)), 0.0
    raw = data.get("paraphrases")
    found: list[str] = []
    if isinstance(raw, list):
        for item in raw:
            text = str(item).strip()
            if not text:
                continue
            if not text.endswith("?"):
                text += "?"
            if text.lower() != question.strip().lower():
                found.append(text)
    if len(found) < 2:
        for extra in _paraphrases(question, random.Random(0)):
            if (
                extra.lower() not in {item.lower() for item in found}
                and extra.lower() != question.strip().lower()
            ):
                found.append(extra)
            if len(found) >= 2:
                break
    return found[:2], result.cost_usd


async def _oos_llm(docs: list[Doc], k: int, model: str) -> tuple[list[Case], float]:
    titles = sorted({doc.title for doc in docs})
    try:
        data, result = await complete_json(model, oos_messages(titles, k), max_tokens=800)
    except LLMError:
        eligible = _offline_oos(docs)
        return assign_ids([_oos_case(question) for _score, question in eligible[:k]]), 0.0
    questions = data.get("questions")
    cases: list[Case] = []
    if isinstance(questions, list):
        for item in questions:
            text = str(item).strip()
            if text:
                cases.append(_oos_case(text))
            if len(cases) >= k:
                break
    if len(cases) < k:
        have = {case.input.lower() for case in cases}
        for _score, question in _offline_oos(docs):
            if question.lower() in have:
                continue
            cases.append(_oos_case(question))
            if len(cases) >= k:
                break
    return assign_ids(cases), result.cost_usd
