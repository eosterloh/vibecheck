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
from .synth import assign_ids, grammar_ok, run_sync, slugify

_SUPPORT_OVERLAP = 0.18
_TYPE_OVERLAP = 0.12
_OOS_MAX_SIMILARITY = 0.12

_IRREGULAR = {
    "kept": "keep",
    "paid": "pay",
    "sent": "send",
    "made": "make",
    "left": "leave",
    "lost": "lose",
    "found": "find",
    "sold": "sell",
    "bought": "buy",
    "told": "tell",
    "wrote": "write",
    "written": "write",
    "went": "go",
    "gone": "go",
    "came": "come",
    "seen": "see",
    "saw": "see",
    "gave": "give",
    "given": "give",
    "took": "take",
    "taken": "take",
    "did": "do",
    "done": "do",
    "got": "get",
    "said": "say",
    "meant": "mean",
    "knew": "know",
    "known": "know",
    "shown": "show",
    "thought": "think",
    "felt": "feel",
    "began": "begin",
    "begun": "begin",
    "became": "become",
    "held": "hold",
    "met": "meet",
    "ran": "run",
    "sat": "sit",
    "stood": "stand",
    "understood": "understand",
    "brought": "bring",
    "caught": "catch",
    "taught": "teach",
    "spent": "spend",
    "built": "build",
    "chose": "choose",
    "chosen": "choose",
    "receiv": "receive",
    "disabl": "disable",
    "failur": "fail",
    "refund": "refund",
}

_FULL_TRANSFORMS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"^how do i (.+)$", re.I), "How can I {0}?"),
    (re.compile(r"^how can i (.+)$", re.I), "How do I {0}?"),
    (re.compile(r"^can we (.+)$", re.I), "Are we able to {0}?"),
    (re.compile(r"^can i (.+)$", re.I), "Is it possible to {0}?"),
    (re.compile(r"^what does (.+) cost per month$", re.I), "How much does {0} cost per month?"),
    (re.compile(r"^what does (.+) cost per month$", re.I), "What is the monthly price of {0}?"),
    (re.compile(r"^how long do you keep (.+)$", re.I), "How long are {0} retained?"),
    (re.compile(r"^how many (.+) can i make$", re.I), "How many {0} am I allowed to make?"),
    (
        re.compile(r"^why did my (.+) stop receiving events$", re.I),
        "Why has my {0} stopped receiving events?",
    ),
)
_SWAPS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bget my money back\b", re.I), "get a refund"),
    (re.compile(r"\bget a refund\b", re.I), "get my money back"),
    (re.compile(r"\blog in\b", re.I), "sign in"),
    (re.compile(r"\bsign in\b", re.I), "log in"),
    (re.compile(r"\bsingle sign-on\b", re.I), "SSO"),
    (re.compile(r"\bSSO\b"), "single sign-on"),
    (re.compile(r"\bAPI requests\b"), "API calls"),
    (re.compile(r"\bAPI calls\b"), "API requests"),
    (re.compile(r"\bwebhook endpoint\b", re.I), "webhook URL"),
    (re.compile(r"\bexport a\b", re.I), "download a"),
    (re.compile(r"\bdownload a\b", re.I), "export a"),
)
_DURATION_RE = re.compile(
    r"\b\d+\s*(?:business\s+)?(?:second|minute|hour|day|week|month|year)s?\b",
    re.I,
)
_MONEY_RE = re.compile(r"\$\s?\d|\b(?:cost|price|refund\w*)\b", re.I)
_COUNT_RE = re.compile(r"\b\d+\b")
_CAUSE_RE = re.compile(r"\b(fail\w*|disabl\w*|error|mismatch|because|until|lock\w*|unhealthy)\b", re.I)
_CAPABILITY_RE = re.compile(r"\b(includ\w*|support\w*|availab\w*|allow\w*|\bcan\b|cannot)\b", re.I)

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
    "How should pasta be boiled so it stays firm?",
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
        reference, sources = _offline_reference(question, docs)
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
        paraphrases = _paraphrases(question, rng, reference)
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


def _expand_equiv(text: str) -> str:
    text = re.sub(r"\bSSO\b", "single sign-on", text)
    text = re.sub(r"\b2FA\b", "two-factor authentication", text, flags=re.I)
    text = re.sub(r"\bget (?:my|your|our) money back\b", "get a refund", text, flags=re.I)
    text = re.sub(r"\blog in\b", "sign in", text, flags=re.I)
    text = re.sub(r"\bsign-in\b", "sign in", text, flags=re.I)
    return text


def _lemmas(text: str) -> set[str]:
    found: set[str] = set()
    for token in content_tokens(_expand_equiv(text)):
        found.add(_IRREGULAR.get(token, token))
    return found


def _question_type(question: str) -> str:
    lowered = question.lower()
    if "how long" in lowered or "how quickly" in lowered or "within how" in lowered:
        return "duration"
    if "how often" in lowered:
        return "frequency"
    if "how many" in lowered:
        return "count"
    if "how much" in lowered or "money back" in lowered or re.search(r"\b(cost|price|refund)\b", lowered):
        return "money"
    if lowered.startswith("why"):
        return "cause"
    if re.match(r"^(can|do|does|is|are)\b", lowered):
        return "capability"
    return "other"


def _type_match(kind: str, sentence: str) -> bool:
    if kind == "duration":
        return _DURATION_RE.search(sentence) is not None
    if kind == "frequency":
        return re.search(r"\bevery\b", sentence, re.I) is not None
    if kind == "count":
        return _COUNT_RE.search(sentence) is not None
    if kind == "money":
        return _MONEY_RE.search(sentence) is not None
    if kind == "cause":
        return _CAUSE_RE.search(sentence) is not None
    if kind == "capability":
        return _CAPABILITY_RE.search(sentence) is not None
    return False


def _norm_sentence(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def _same_fact(left: str, right: str) -> bool:
    """True when two sentences are the same kind of fact, not merely the same topic."""
    a = _lemmas(left)
    b = _lemmas(right)
    if not a or not b:
        return False
    return len(a & b) / ((len(a) * len(b)) ** 0.5) >= 0.72


def _sentence_score(question: str, sentence: str, doc: Doc) -> tuple[float, float, int]:
    query = _lemmas(question)
    sent = _lemmas(sentence)
    if not query or not sent:
        return 0.0, 0.0, 0
    overlap = len(query & sent) / len(query)
    kind = _question_type(question)
    score = overlap
    if kind != "other":
        score += 0.40 if _type_match(kind, sentence) else -0.25
    label = f"{doc.path} {doc.title}"
    if query & _lemmas(label):
        score += 0.10
    if re.match(r"^if\b", sentence, re.I):
        score -= 0.55
    cause_hits = len(_CAUSE_RE.findall(sentence)) if kind == "cause" else 0
    return score, overlap, cause_hits


def _offline_reference(question: str, docs: Sequence[Doc]) -> tuple[str | None, list[str]]:
    """Pick the sentence whose wording and answer type best support the question."""
    if not question.strip() or not docs:
        return None, []
    scored: list[tuple[float, float, int, int, int, str, str]] = []
    for doc_index, doc in enumerate(docs):
        for sent_index, sentence in enumerate(sentences(doc.text)):
            score, overlap, cause_hits = _sentence_score(question, sentence, doc)
            scored.append((score, overlap, cause_hits, doc_index, sent_index, sentence, doc.id))
    if not scored:
        return None, []
    scored.sort(
        key=lambda item: (-item[0], -item[2], -int(_COUNT_RE.search(item[5]) is not None), item[3], item[4])
    )
    best_score, best_overlap, _hits, _doc_index, _sent_index, best_sentence, _doc_id = scored[0]
    kind = _question_type(question)
    typed = kind != "other" and _type_match(kind, best_sentence)
    if best_overlap < _TYPE_OVERLAP or (not typed and best_overlap < _SUPPORT_OVERLAP):
        return None, []
    if best_score <= 0 and best_overlap < _SUPPORT_OVERLAP:
        return None, []
    chosen = [scored[0]]
    best_path = docs[scored[0][3]].path
    seen_text = {_norm_sentence(best_sentence)}
    for item in scored[1:]:
        if len(chosen) >= 3 or item[0] < best_score - 0.02:
            break
        if docs[item[3]].path != best_path or not _same_fact(best_sentence, item[5]):
            continue
        key = _norm_sentence(item[5])
        if key in seen_text:
            continue
        seen_text.add(key)
        chosen.append(item)
    chosen.sort(key=lambda item: (item[3], item[4]))
    reference = " ".join(item[5] for item in chosen)
    sources: list[str] = []
    for item in chosen:
        if item[6] not in sources:
            sources.append(item[6])
    supported = [doc_id for doc_id in sources if _source_supports(reference, doc_id, docs)]
    return reference, supported or sources


def _source_supports(reference: str, doc_id: str, docs: Sequence[Doc]) -> bool:
    return any(doc.id == doc_id and coverage(reference, doc.text) >= 0.6 for doc in docs)


def _norm_q(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def _more_than_prefix(original: str, paraphrase: str) -> bool:
    left = _norm_q(original)
    right = _norm_q(paraphrase)
    if not left or not right or left == right:
        return False
    return not (right.endswith(left) or left.endswith(right))


def _paraphrases(question: str, rng: random.Random, reference: str | None = None) -> list[str]:
    """Up to two meaning-preserving paraphrases. Skip a rewrite that is only a prefix."""
    del rng
    original = question.strip()
    body = original[:-1].strip() if original.endswith("?") else original
    found: list[str] = []
    seen = {_norm_q(original)}

    def consider(candidate: str) -> None:
        cleaned = " ".join(candidate.split())
        if not cleaned.endswith("?"):
            cleaned += "?"
        if cleaned[0].islower():
            cleaned = cleaned[0].upper() + cleaned[1:]
        key = _norm_q(cleaned)
        if key in seen or not _more_than_prefix(original, cleaned):
            return
        if not grammar_ok(cleaned, reference):
            return
        seen.add(key)
        found.append(cleaned)

    for pattern, template in _FULL_TRANSFORMS:
        match = pattern.match(body)
        if match:
            consider(template.format(*match.groups()))
        if len(found) >= 2:
            return found[:2]
    for pattern, replacement in _SWAPS:
        if pattern.search(original):
            consider(pattern.sub(replacement, original, count=1))
        if len(found) >= 2:
            break
    return found[:2]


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
        if _offline_reference(question, docs)[0] is None:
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
            reference, sources = _offline_reference(question, docs)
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
                reference, sources = _offline_reference(question, docs)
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
        return _paraphrases(question, random.Random(0), None), 0.0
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
        for extra in _paraphrases(question, random.Random(0), None):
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
