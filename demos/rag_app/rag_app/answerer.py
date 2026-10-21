"""Deterministic stand-in for the docs LLM, with a little simulated temperature."""

from __future__ import annotations

import random
import re
from dataclasses import dataclass

from rag_app.config import Settings
from rag_app.retriever import Chunk, Retriever, tokenize

REFUSAL = "I couldn't find that in the Parcelpath documentation."

# Plausible claims that are intentionally absent from the docs.
UNSUPPORTED = (
    "Yes, that's available on every plan and usually takes about 3 business days.",
    "Parcelpath enables this by default after a quick review of the workspace.",
    "You can assume this is already turned on for the whole account.",
)

EMBELLISHMENTS = (
    "Our support team can also enable this for you within 24 hours.",
    "This applies to all plans, including the free tier.",
    "You can also change this from the mobile app.",
)

_MIN_SCORE = 0.35
_SECOND_RATIO = 0.6
_HEADING_RE = re.compile(r"^#{1,6}\s+")
_BULLET_RE = re.compile(r"^[-*]\s+")
_SENT_RE = re.compile(r"(?<=[.!?])\s+")


def split_sentences(text: str) -> list[str]:
    pieces: list[str] = []
    for line in text.splitlines():
        if _HEADING_RE.match(line):
            continue
        stripped = _BULLET_RE.sub("", line.strip())
        if stripped:
            pieces.append(stripped)
    body = " ".join(pieces)
    return [part.strip() for part in _SENT_RE.split(body) if part.strip()]


def _digit_count(sentence: str) -> int:
    return sum(1 for token in tokenize(sentence) if any(ch.isdigit() for ch in token))


def _shorten(sentence: str) -> str:
    words = sentence.split()
    if len(words) > 20:
        return " ".join(words[:12]) + "..."
    return sentence


@dataclass(frozen=True)
class AnswerResult:
    answer: str
    chunks: list[Chunk]
    backend: str = "offline"
    model: str | None = None


class Answerer:
    def __init__(self, settings: Settings, retriever: Retriever, rng: random.Random) -> None:
        self.settings = settings
        self.retriever = retriever
        self.rng = rng

    async def answer_async(self, question: str) -> AnswerResult:
        """Prefer the LLM backend when configured; otherwise the deterministic answerer."""
        k = self.settings.top_k
        hits = self.retriever.search(question, k) if k > 0 else []
        chunks = [chunk for chunk, _score in hits]
        if self.settings.answer_backend == "llm":
            from rag_app.llm_backend import complete_answer

            produced = await complete_answer(question, chunks, self.settings)
            if produced is not None:
                text, model = produced
                return AnswerResult(text, chunks, backend="llm", model=model)
        result = self.answer(question)
        if self.settings.answer_backend == "llm":
            return AnswerResult(result.answer, result.chunks, backend="fallback")
        return result

    def answer(self, question: str) -> AnswerResult:
        k = self.settings.top_k
        hits = self.retriever.search(question, k) if k > 0 else []
        chunks = [chunk for chunk, _score in hits]
        ranked = self._ranked(question, chunks)
        below = not ranked or ranked[0][2] < _MIN_SCORE
        parts = self._parts(ranked, below)
        text = " ".join(parts)
        if self.settings.noise > 0 and self.rng.random() < self.settings.noise:
            text = self._perturb(text)
        if self.settings.noop:
            # Trailing space is stripped, so NOOP=1 matches the grounded path.
            text = f"{text} ".strip()
        return AnswerResult(text, chunks)

    def _parts(self, ranked: list[tuple[int, str, float]], below: bool) -> list[str]:
        degraded = self.settings.prompt == "degraded"
        if degraded and below:
            parts = [self.rng.choice(UNSUPPORTED)]
        elif below:
            return [REFUSAL]
        elif self.settings.model == "small":
            pick = ranked[0]
            if len(ranked) > 1 and self.rng.random() < 0.3:
                pick = ranked[1]
            parts = [_shorten(pick[1])]
        else:
            chosen = [ranked[0]]
            if len(ranked) > 1 and ranked[1][2] >= _SECOND_RATIO * ranked[0][2]:
                chosen.append(ranked[1])
            chosen.sort(key=lambda item: item[0])
            parts = [item[1] for item in chosen]
        if degraded and self.settings.model != "small" and self.rng.random() < 0.6:
            parts.append(self.rng.choice(EMBELLISHMENTS))
        return parts

    def _ranked(self, question: str, chunks: list[Chunk]) -> list[tuple[int, str, float]]:
        found: list[tuple[int, str, float]] = []
        index = 0
        for chunk in chunks:
            for sentence in split_sentences(chunk.text):
                found.append((index, sentence, self._score(question, sentence)))
                index += 1
        found.sort(key=lambda item: (-item[2], -_digit_count(item[1]), item[0]))
        return found

    def _score(self, question: str, sentence: str) -> float:
        query = list(dict.fromkeys(tokenize(question)))
        if not query:
            return 0.0
        weights = [self.retriever.idf.get(token, 0.0) for token in query]
        total = sum(weights)
        if total <= 0.0:
            return 0.0
        present = set(tokenize(sentence))
        hit = sum(weight for token, weight in zip(query, weights, strict=True) if token in present)
        return hit / total

    def _perturb(self, text: str) -> str:
        sentences = split_sentences(text)
        roll = self.rng.randrange(3)
        if roll == 0 and len(sentences) >= 2:
            return sentences[0]
        if roll == 1:
            return f"According to the docs, {text}"
        if roll == 2 and len(sentences) >= 2:
            return " ".join([sentences[1], sentences[0], *sentences[2:]])
        return text
