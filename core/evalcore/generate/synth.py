"""Synthesize evaluation cases from documentation chunks."""

from __future__ import annotations

import asyncio
import random
import re
import threading
from collections import defaultdict
from collections.abc import Callable, Coroutine, Sequence
from typing import Any, Protocol, runtime_checkable

from ..llm import LLMError, complete_json
from ..models import Case
from ..textutil import NUMBER_WORDS, STOPWORDS, content_tokens, norm_number, sentences, stem
from .docs import Doc
from .prompts import multihop_messages, synth_messages

_PRONOUN_START = re.compile(r"^(it|this|these|those|they|that|he|she|their|its|such)\b", re.I)
_AMBIGUOUS = frozenset({"it", "this", "they", "that"})
_MODAL_RE = re.compile(
    r"\b(can|must|will|is|are|supports|includes|requires|allows|supported|included|required|allowed)\b",
    re.I,
)
_NUMBER_RE = re.compile(r"\$\s?\d|\b\d+(?:[.,]\d+)?%?\b")
_DURATION_RE = re.compile(
    r"\b\d+\s*(?:business\s+)?(?:day|hour|minute|second|week|month|year)s?\b",
    re.I,
)
_LIMIT_RE = re.compile(r"\b(limit|maximum|minimum|up to|at least)\b", re.I)
_PROPER = frozenset({"cinderwick", "wickery", "hearth", "foundry", "ifra"})
_GENERIC = frozenset(
    {
        "also",
        "document",
        "documentation",
        "following",
        "information",
        "per",
        "section",
        "using",
        "via",
        "within",
    }
)
_PREPOSITIONS = "for|from|with|before|after|during|while|into|per|in|on|at|by|of|once|when|where|that"


class GeneratorUnavailableError(Exception):
    """A synthesis backend is not installed or cannot run here."""


@runtime_checkable
class Generator(Protocol):
    name: str

    def generate(self, docs: list[Doc], seeds: list[str], n: int, *, seed: int) -> list[Case]: ...


@runtime_checkable
class QuestionSynth(Protocol):
    name: str
    model: str
    cost_usd: float

    def synthesize(self, docs: list[Doc], n: int, rng: random.Random) -> list[Case]: ...


def run_sync[T](factory: Callable[[], Coroutine[Any, Any, T]]) -> T:
    """Run ``factory`` to completion, even when an event loop is already running."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(factory())

    result: list[T] = []
    error: list[BaseException] = []

    def _worker() -> None:
        try:
            result.append(asyncio.run(factory()))
        except Exception as exc:
            error.append(exc)

    thread = threading.Thread(target=_worker, daemon=True)
    thread.start()
    thread.join()
    if error:
        raise error[0]
    return result[0]


def slugify(text: str, limit: int = 48) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    if len(slug) > limit:
        slug = slug[:limit].rstrip("-")
    return slug or "case"


def assign_ids(cases: list[Case]) -> list[Case]:
    used: set[str] = set()
    out: list[Case] = []
    for case in cases:
        base = case.id or "case"
        if len(base) > 48:
            base = base[:48].rstrip("-") or "case"
        candidate = base
        if candidate in used:
            number = 2
            while True:
                suffix = f"-{number}"
                trimmed = base[: max(1, 48 - len(suffix))].rstrip("-") or "case"
                candidate = f"{trimmed}{suffix}"
                if candidate not in used:
                    break
                number += 1
        used.add(candidate)
        out.append(case if candidate == case.id else case.model_copy(update={"id": candidate}))
    return out


def _leading_word(question: str) -> str:
    match = re.match(r"[A-Za-z]+", question.strip())
    return match.group(0).lower() if match else ""


def _acceptable(question: str, reference: str) -> bool:
    question = " ".join(question.split())
    if not question.endswith("?"):
        return False
    if len(question.split()) < 4:
        return False
    if _leading_word(question) in _AMBIGUOUS:
        return False
    if question.rstrip("?").strip().lower() == reference.strip().rstrip(".").lower():
        return False
    ref_tokens = set(content_tokens(reference))
    if len(ref_tokens) < 3:
        return False
    shared = ref_tokens & set(content_tokens(question))
    if len(shared) / len(ref_tokens) > 0.9:
        return False
    need = 2 if len(ref_tokens) >= 4 else 1
    return len(shared) >= need


def _squash(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip().rstrip(".")).strip()


def _as_np(text: str) -> str:
    text = _squash(text)
    text = re.sub(r"^(The|A|An)\b", lambda match: match.group(0).lower(), text, count=1)
    parts = text.split(" ")
    if not parts or not parts[0]:
        return text
    first = parts[0]
    proper = first.lower() in _PROPER or (first.isupper() and len(first) > 1 and first.isalpha())
    if not proper:
        parts[0] = first[:1].lower() + first[1:]
    return " ".join(parts)


def _strip_article(text: str) -> str:
    return re.sub(r"^(the|a|an)\s+", "", _squash(text), count=1, flags=re.I)


def _nounish(text: str, limit: int = 4) -> str:
    head = re.split(rf"\b(?:{_PREPOSITIONS})\b", text, maxsplit=1, flags=re.I)[0]
    kept: list[str] = []
    for word in re.findall(r"[A-Za-z][A-Za-z0-9'-]*", head):
        if word.lower() in STOPWORDS or any(ch.isdigit() for ch in word):
            continue
        if (word.isupper() and len(word) > 1) or (word[0].isupper() and word.lower() in _PROPER):
            kept.append(word)
        else:
            kept.append(word.lower())
        if len(kept) >= limit:
            break
    return " ".join(kept)


def _content_surfaces(sentence: str) -> list[str]:
    surfaces: list[str] = []
    seen: set[str] = set()
    for raw in re.findall(r"[A-Za-z0-9]+(?:[.,][0-9]+)*%?|\$[0-9][0-9.,]*", sentence):
        low = raw.lower()
        mapped = NUMBER_WORDS.get(low, low)
        if mapped in STOPWORDS or low in STOPWORDS:
            continue
        if any(ch.isdigit() for ch in mapped) or raw.startswith("$"):
            key = norm_number(raw if raw.startswith("$") else mapped)
        else:
            key = stem(mapped)
        if not key or key in seen or key in _GENERIC or key in STOPWORDS:
            continue
        seen.add(key)
        if (
            raw.startswith("$")
            or any(ch.isdigit() for ch in raw)
            or (raw.isupper() and len(raw) > 1)
            or (raw[0].isupper() and raw.lower() in _PROPER)
        ):
            surfaces.append(raw)
        else:
            surfaces.append(low)
    return surfaces


def _pick_terms(sentence: str, k: int, *, drop_numbers: bool = False) -> list[str]:
    surfaces = _content_surfaces(sentence)
    if drop_numbers:
        surfaces = [
            item for item in surfaces if not any(ch.isdigit() for ch in item) and not item.startswith("$")
        ]
    if not surfaces:
        return []
    ranked = sorted(range(len(surfaces)), key=lambda index: (-len(re.sub(r"\W", "", surfaces[index])), index))
    chosen = sorted(ranked[: min(k, len(surfaces))])
    return [surfaces[index] for index in chosen]


def _first_ok(candidates: Sequence[str | None], reference: str) -> str | None:
    for candidate in candidates:
        if candidate and _acceptable(candidate, reference):
            return " ".join(candidate.split())
    return None


def _q_can_be_within(sentence: str) -> str | None:
    match = re.match(
        r"^(?P<x>.+?)\s+can\s+be\s+(?P<y>.+?)\s+within\s+\d+.+$",
        sentence.strip().rstrip("."),
        re.I,
    )
    if not match:
        return None
    return f"Within what time can {_as_np(match.group('x'))} be {_as_np(match.group('y'))}?"


def _q_can_within(sentence: str) -> str | None:
    match = re.match(
        r"^(?P<subj>.+?)\s+can\s+(?P<rest>.+?)\s+within\s+\d+\s+\w+",
        sentence.strip().rstrip("."),
        re.I,
    )
    if not match or re.search(r"\bbe\b", match.group("rest"), re.I):
        return None
    rest = _nounish(match.group("rest"), limit=8)
    if not rest:
        return None
    return f"Within what time can {_as_np(match.group('subj'))} {rest}?"


def _q_takes(sentence: str) -> str | None:
    match = re.match(r"^(?P<x>.+?)\s+(?P<verb>takes?)\s+\d+\s+\w+", sentence.strip().rstrip("."), re.I)
    if not match:
        return None
    helper = "do" if match.group("verb").lower() == "take" else "does"
    return f"How long {helper} {_as_np(match.group('x'))} take?"


def _q_price(sentence: str) -> str | None:
    match = re.match(r"^(?P<x>.+?)\s+costs?\s+\$\d", sentence.strip(), re.I)
    if match:
        return f"What is the {_as_np(_strip_article(match.group('x')))} price?"
    match = re.match(r"^(?P<x>.+?\bprice)\s+is\s+\$\d", sentence.strip(), re.I)
    if match:
        return f"What is the {_as_np(_strip_article(match.group('x')))}?"
    if re.search(r"\$\s?\d", sentence):
        terms = _pick_terms(sentence, 3, drop_numbers=True)
        if terms:
            return f"What is the price for {' '.join(terms)}?"
    return None


def _q_maximum(sentence: str) -> str | None:
    match = re.match(
        r"^(?P<x>.+?)\s+(?:allows?|has|have)\s+a\s+maximum\s+of\s+\d+\s+(?P<y>.+)$",
        sentence.strip().rstrip("."),
        re.I,
    )
    if not match:
        return None
    noun = _nounish(match.group("y"))
    if not noun:
        return None
    subject = _nounish(match.group("x"), limit=3)
    if subject:
        return f"What is the maximum number of {noun} for {subject}?"
    return f"What is the maximum number of {noun}?"


def _q_up_to(sentence: str) -> str | None:
    match = re.match(
        r"^(?P<x>.+?)\s+allows?\s+up\s+to\s+\d+\s+(?P<y>.+)$",
        sentence.strip().rstrip("."),
        re.I,
    )
    if not match:
        return None
    noun = _nounish(match.group("y"))
    if not noun:
        return None
    return f"How many {noun} does {_as_np(match.group('x'))} allow?"


def _q_includes(sentence: str) -> str | None:
    match = re.match(r"^(?P<x>.+?)\s+includes?\s+(?P<y>.+)$", sentence.strip().rstrip("."), re.I)
    if not match or not re.search(r"\d", match.group("y")):
        return None
    noun = _nounish(match.group("y"))
    if not noun:
        return None
    return f"How many {noun} does {_as_np(match.group('x'))} include?"


def _q_supports(sentence: str) -> str | None:
    match = re.match(r"^(?P<x>.+?)\s+supports?\s+(?P<y>.+)$", sentence.strip().rstrip("."), re.I)
    if not match:
        return None
    feature = _nounish(match.group("y"), limit=6)
    if not feature:
        return None
    subject = _as_np(match.group("x"))
    if re.search(r",|\band\b", match.group("y"), re.I):
        return f"Which {feature} does {subject} support?"
    return f"Does {subject} support {feature}?"


def _q_requires(sentence: str) -> str | None:
    match = re.match(r"^(?P<x>.+?)\s+requires?\s+(?P<y>.+)$", sentence.strip().rstrip("."), re.I)
    if not match:
        return None
    terms = _pick_terms(match.group("y"), 2, drop_numbers=True)
    subject = _as_np(match.group("x"))
    if terms:
        return f"What does {subject} require regarding {' '.join(terms)}?"
    return f"What does {subject} require?"


def _q_must(sentence: str) -> str | None:
    match = re.match(r"^(?P<x>.+?)\s+must\s+(?P<y>.+)$", sentence.strip().rstrip("."), re.I)
    if not match:
        return None
    words = [
        word for word in re.findall(r"[A-Za-z][A-Za-z'-]*", match.group("y")) if word.lower() not in STOPWORDS
    ]
    if not words:
        return f"What must {_as_np(match.group('x'))} do?"
    verb = words[0].lower()
    extra = " ".join(word.lower() for word in words[1:3])
    if extra:
        return f"What must {_as_np(match.group('x'))} {verb} about {extra}?"
    return f"What must {_as_np(match.group('x'))} {verb}?"


def _q_is(sentence: str) -> str | None:
    match = re.match(
        r"^(?P<x>.+?)\s+(?P<verb>is|are)\s+(?P<y>.+)$",
        sentence.strip().rstrip("."),
        re.I,
    )
    if not match or not 1 <= len(match.group("x").split()) <= 6:
        return None
    verb = "are" if match.group("verb").lower() == "are" else "is"
    return f"What {verb} {_as_np(match.group('x'))}?"


def _q_within_generic(sentence: str) -> str | None:
    match = re.match(r"^(?P<x>.+?)\s+within\s+\d+\s+", sentence.strip().rstrip("."), re.I)
    if not match or not _DURATION_RE.search(sentence):
        return None
    subject = _squash(match.group("x"))
    if len(subject.split()) > 10:
        subject = " ".join(_pick_terms(subject, 4))
    if not subject:
        return None
    return f"Within what time does {_as_np(subject)} happen?"


def _fallback(sentence: str, title: str, reference: str) -> str | None:
    terms = _pick_terms(sentence, 4)
    heading = title.strip() or "documentation"
    while terms:
        quoted = " ".join(terms)
        candidates = [
            f"What does the {heading} documentation say about {quoted}?",
            f"What does the documentation say about {quoted}?",
        ]
        chosen = _first_ok(candidates, reference)
        if chosen:
            return chosen
        terms = terms[:-1]
    return None


def _question_from(sentence: str, title: str, reference: str) -> str | None:
    builders = (
        _q_can_be_within,
        _q_can_within,
        _q_takes,
        _q_price,
        _q_maximum,
        _q_up_to,
        _q_includes,
        _q_supports,
        _q_requires,
        _q_must,
        _q_is,
        _q_within_generic,
    )
    chosen = _first_ok([builder(sentence) for builder in builders], reference)
    if chosen:
        return chosen
    return _fallback(sentence, title, reference)


def _usable(sentence: str) -> bool:
    count = len(sentence.split())
    return 8 <= count <= 40 and _PRONOUN_START.match(sentence) is None


def _informative(sentence: str) -> bool:
    return bool(
        _NUMBER_RE.search(sentence)
        or _DURATION_RE.search(sentence)
        or _LIMIT_RE.search(sentence)
        or _MODAL_RE.search(sentence)
    )


def _reference_at(sents: list[str], index: int) -> str:
    reference = sents[index]
    if index + 1 < len(sents) and _PRONOUN_START.match(sents[index + 1]):
        reference = f"{reference} {sents[index + 1]}"
    return reference


def _case(question: str, reference: str | None, sources: list[str], origin: str) -> Case:
    text = question.strip()
    if text and not text.endswith("?"):
        text += "?"
    return Case(id=slugify(text), input=text, reference=reference, sources=sources, origin=origin)


class OfflineSynth:
    """Deterministic rule-based question writer. No network calls."""

    name = "offline"
    model = "offline"

    def __init__(self) -> None:
        self.cost_usd = 0.0

    def synthesize(self, docs: list[Doc], n: int, rng: random.Random) -> list[Case]:
        del rng
        self.cost_usd = 0.0
        if n <= 0:
            return []
        per_doc: list[list[tuple[str, str, Doc]]] = []
        for doc in docs:
            found = sentences(doc.text)
            ranked: list[tuple[int, int, str, str]] = []
            for index, sentence in enumerate(found):
                if not _usable(sentence):
                    continue
                priority = 0 if _informative(sentence) else 1
                ranked.append((priority, index, sentence, _reference_at(found, index)))
            ranked.sort(key=lambda item: (item[0], item[1]))
            per_doc.append([(sentence, reference, doc) for _, _, sentence, reference in ranked])

        seen: set[str] = set()
        cases: list[Case] = []
        while len(cases) < n and any(per_doc):
            progressed = False
            for bucket in per_doc:
                if len(cases) >= n or not bucket:
                    continue
                sentence, reference, doc = bucket.pop(0)
                progressed = True
                if sentence in seen:
                    continue
                question = _question_from(sentence, doc.title, reference)
                if question is None:
                    continue
                seen.add(sentence)
                cases.append(_case(question, reference, [doc.id], "generated"))
            if not progressed:
                break
        return assign_ids(cases)


class LLMSynth:
    """One JSON completion per sampled chunk (or chunk pair, when multi-hop)."""

    name = "llm"

    def __init__(self, model: str, *, multi_hop: bool = False) -> None:
        self.model = model
        self.multi_hop = multi_hop
        self.cost_usd = 0.0

    def synthesize(self, docs: list[Doc], n: int, rng: random.Random) -> list[Case]:
        cases, cost = run_sync(lambda: self._synthesize(docs, n, rng))
        self.cost_usd = cost
        return cases

    async def _synthesize(self, docs: list[Doc], n: int, rng: random.Random) -> tuple[list[Case], float]:
        if n <= 0 or not docs:
            return [], 0.0
        cost = 0.0
        cases: list[Case] = []
        errors: list[str] = []
        if self.multi_hop:
            pairs = _sample_pairs(docs, n, rng)
            for left, right in pairs:
                try:
                    data, result = await complete_json(
                        self.model,
                        multihop_messages(
                            title_a=left.title,
                            source_a=left.id,
                            text_a=left.text,
                            title_b=right.title,
                            source_b=right.id,
                            text_b=right.text,
                        ),
                        max_tokens=500,
                    )
                except LLMError as exc:
                    errors.append(str(exc))
                    continue
                cost += result.cost_usd
                question = str(data.get("question") or "").strip()
                answer = str(data.get("answer") or "").strip()
                if question and answer:
                    cases.append(_case(question, answer, [left.id, right.id], "generated_multihop"))
        else:
            for doc in _sample_docs(docs, n, rng):
                try:
                    data, result = await complete_json(
                        self.model,
                        synth_messages(title=doc.title, source_id=doc.id, text=doc.text),
                        max_tokens=500,
                    )
                except LLMError as exc:
                    errors.append(str(exc))
                    continue
                cost += result.cost_usd
                question = str(data.get("question") or "").strip()
                answer = str(data.get("answer") or "").strip()
                if question and answer:
                    cases.append(_case(question, answer, [doc.id], "generated"))
        if not cases and errors:
            raise LLMError(errors[-1])
        return assign_ids(cases), cost


def _sample_docs(docs: list[Doc], n: int, rng: random.Random) -> list[Doc]:
    source = list(docs)
    picked: list[Doc] = []
    while len(picked) < n:
        rng.shuffle(source)
        need = n - len(picked)
        picked.extend(source[:need])
        if len(source) >= need:
            break
    return picked


def _sample_pairs(docs: list[Doc], n: int, rng: random.Random) -> list[tuple[Doc, Doc]]:
    grouped: dict[str, list[Doc]] = defaultdict(list)
    for doc in docs:
        grouped[doc.path].append(doc)
    pairs: list[tuple[Doc, Doc]] = []
    for path in sorted(grouped):
        items = list(grouped[path])
        rng.shuffle(items)
        if len(items) < 2:
            continue
        for index in range(len(items) - 1):
            pairs.append((items[index], items[index + 1]))
    rng.shuffle(pairs)
    return pairs[:n]


class RagasSynth:
    """Best-effort wrapper around ragas 0.2 TestsetGenerator.

    Raises ``GeneratorUnavailableError`` when ragas is not installed.
    """

    name = "ragas"

    def __init__(self, model: str = "default") -> None:
        self.model = model
        self.cost_usd = 0.0

    def synthesize(self, docs: list[Doc], n: int, rng: random.Random) -> list[Case]:
        del rng
        self.cost_usd = 0.0
        try:
            import ragas  # noqa: F401
        except ImportError as exc:
            raise GeneratorUnavailableError(
                "ragas is not installed: uv pip install 'evalcore[ragas]'"
            ) from exc
        return assign_ids(self._from_ragas(docs, n))

    def _from_ragas(self, docs: list[Doc], n: int) -> list[Case]:
        import importlib

        testset_mod = importlib.import_module("ragas.testset")
        generator_cls = testset_mod.TestsetGenerator
        documents = _langchain_documents(docs)
        generator: Any = _ragas_generator(generator_cls, self.model)
        testset: Any = generator.generate_with_langchain_docs(documents, testset_size=n)
        frame: Any = testset.to_pandas()
        records = frame.to_dict(orient="records")
        cases: list[Case] = []
        if not isinstance(records, list):
            return cases
        for row in records:
            if not isinstance(row, dict):
                continue
            question = str(row.get("user_input") or row.get("question") or "").strip()
            if not question:
                continue
            reference_raw = row.get("reference")
            reference = str(reference_raw).strip() if reference_raw else None
            contexts = _as_str_list(row.get("reference_contexts"))
            synthesizer = str(row.get("synthesizer_name") or "")
            origin = "generated_multihop" if "multi" in synthesizer.lower() else "generated"
            cases.append(_case(question, reference, _match_sources(contexts, docs), origin))
        return cases


def _as_str_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    if isinstance(value, list | tuple):
        return [str(item) for item in value if item]
    return [str(value)]


def _langchain_documents(docs: list[Doc]) -> list[Any]:
    import importlib

    try:
        module = importlib.import_module("langchain_core.documents")
    except ImportError:
        module = importlib.import_module("langchain.schema")
    document_cls = module.Document
    return [
        document_cls(page_content=doc.text, metadata={"id": doc.id, "source": doc.path, "title": doc.title})
        for doc in docs
    ]


def _ragas_generator(generator_cls: Any, model: str) -> Any:
    import importlib

    try:
        llm_mod = importlib.import_module("ragas.llms")
        embed_mod = importlib.import_module("ragas.embeddings")
        llm = llm_mod.llm_factory(model)
        embeddings = embed_mod.embedding_factory()
        return generator_cls(llm=llm, embedding_model=embeddings)
    except Exception:
        try:
            return generator_cls.from_langchain()
        except Exception:
            return generator_cls()


def _match_sources(contexts: list[str], docs: list[Doc]) -> list[str]:
    sources: list[str] = []
    for context in contexts:
        stripped = context.strip()
        matched = False
        for doc in docs:
            if stripped == doc.text.strip() or stripped in doc.text or doc.text in stripped:
                if doc.id not in sources:
                    sources.append(doc.id)
                matched = True
                break
        if not matched and stripped and stripped not in sources:
            sources.append(stripped[:80])
    return sources
