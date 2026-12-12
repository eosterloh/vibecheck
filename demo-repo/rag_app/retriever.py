"""Heading-aware chunking and BM25 retrieval over the Parcelpath docs."""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import numpy as np

K1 = 1.5
B = 0.75
_MAX_WORDS = 120

_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*?)\s*$")
_TOKEN_RE = re.compile(r"\$[0-9][0-9.,]*|[a-z0-9]+(?:[.,][0-9]+)*%?", re.I)

STOPWORDS = frozenset(
    {
        "a",
        "about",
        "above",
        "after",
        "again",
        "against",
        "all",
        "am",
        "an",
        "and",
        "any",
        "are",
        "as",
        "at",
        "be",
        "because",
        "been",
        "before",
        "being",
        "below",
        "between",
        "both",
        "but",
        "by",
        "can",
        "could",
        "did",
        "do",
        "does",
        "doing",
        "down",
        "during",
        "each",
        "few",
        "for",
        "from",
        "further",
        "had",
        "has",
        "have",
        "having",
        "he",
        "her",
        "here",
        "hers",
        "herself",
        "him",
        "himself",
        "his",
        "how",
        "i",
        "if",
        "in",
        "into",
        "is",
        "it",
        "its",
        "itself",
        "just",
        "me",
        "more",
        "most",
        "my",
        "myself",
        "no",
        "nor",
        "not",
        "now",
        "of",
        "off",
        "on",
        "once",
        "only",
        "or",
        "other",
        "our",
        "ours",
        "ourselves",
        "out",
        "over",
        "own",
        "same",
        "she",
        "should",
        "so",
        "some",
        "such",
        "than",
        "that",
        "the",
        "their",
        "theirs",
        "them",
        "themselves",
        "then",
        "there",
        "these",
        "they",
        "this",
        "those",
        "through",
        "to",
        "too",
        "under",
        "until",
        "up",
        "very",
        "was",
        "we",
        "were",
        "what",
        "when",
        "where",
        "which",
        "while",
        "who",
        "whom",
        "why",
        "will",
        "with",
        "would",
        "you",
        "your",
        "yours",
        "yourself",
        "yourselves",
        "also",
        "may",
        "might",
        "must",
        "shall",
        "much",
        "many",
        "often",
        "long",
        "per",
        "via",
        "please",
    }
)

_NUMBER_WORDS = {
    "zero": "0",
    "one": "1",
    "two": "2",
    "three": "3",
    "four": "4",
    "five": "5",
    "six": "6",
    "seven": "7",
    "eight": "8",
    "nine": "9",
    "ten": "10",
    "eleven": "11",
    "twelve": "12",
    "fifteen": "15",
    "twenty": "20",
    "thirty": "30",
    "forty": "40",
    "fifty": "50",
    "sixty": "60",
    "ninety": "90",
    "hundred": "100",
}


@dataclass(frozen=True)
class Chunk:
    path: str
    title: str
    text: str
    line_start: int
    line_end: int

    @property
    def id(self) -> str:
        return f"{self.path}#L{self.line_start}-L{self.line_end}"


def stem(token: str) -> str:
    if token.isdigit() or len(token) <= 3:
        return token
    for suffix in ("ations", "ation", "ings", "ing", "edly", "ies", "ied", "ed", "es", "ly", "s"):
        if token.endswith(suffix) and len(token) - len(suffix) >= 3:
            base = token[: -len(suffix)]
            if suffix in ("ies", "ied"):
                base += "y"
            return base
    return token


def tokenize(text: str) -> list[str]:
    tokens: list[str] = []
    for raw in _TOKEN_RE.findall(text):
        word = raw.lower().replace(",", "")
        if word.startswith("$"):
            word = word[1:]
        if re.fullmatch(r"\d+\.0+", word):
            word = word.split(".", 1)[0]
        word = _NUMBER_WORDS.get(word, word)
        if word in STOPWORDS:
            continue
        if any(ch.isdigit() for ch in word):
            tokens.append(word)
        else:
            tokens.append(stem(word))
    return tokens


def _word_count(text: str) -> int:
    return len(text.split())


def _paragraphs(lines: list[str], start: int, end: int) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    index = start
    while index < end:
        if not lines[index].strip():
            index += 1
            continue
        stop = index + 1
        while stop < end and lines[stop].strip():
            stop += 1
        spans.append((index, stop))
        index = stop
    return spans


def _make_chunk(rel: str, title: str, lines: list[str], start: int, end: int) -> Chunk:
    while start < end and not lines[start].strip():
        start += 1
    while end > start and not lines[end - 1].strip():
        end -= 1
    text = "\n".join(lines[start:end]).strip()
    return Chunk(rel, title, text, start + 1, end)


def _split_section(rel: str, title: str, lines: list[str], start: int, end: int) -> list[Chunk]:
    paragraphs = _paragraphs(lines, start, end)
    if not paragraphs:
        return []
    chunks: list[Chunk] = []
    buf_start, buf_end = paragraphs[0]
    buf_words = _word_count("\n".join(lines[buf_start:buf_end]))
    for para_start, para_end in paragraphs[1:]:
        para_words = _word_count("\n".join(lines[para_start:para_end]))
        if buf_words + para_words > _MAX_WORDS and buf_words > 0:
            chunks.append(_make_chunk(rel, title, lines, buf_start, buf_end))
            buf_start, buf_end, buf_words = para_start, para_end, para_words
        else:
            buf_end = para_end
            buf_words += para_words
    chunks.append(_make_chunk(rel, title, lines, buf_start, buf_end))
    return chunks


def chunk_file(path: Path, rel: str) -> list[Chunk]:
    lines = path.read_text(encoding="utf-8").splitlines()
    headings: list[tuple[int, str]] = []
    for index, line in enumerate(lines):
        match = _HEADING_RE.match(line)
        if match:
            headings.append((index, match.group(2).strip() or path.stem))
    if not headings:
        return _split_section(rel, path.stem, lines, 0, len(lines)) if lines else []

    sections: list[tuple[str, int, int]] = []
    if headings[0][0] > 0:
        sections.append((headings[0][1], 0, headings[0][0]))
    for index, (start, title) in enumerate(headings):
        stop = headings[index + 1][0] if index + 1 < len(headings) else len(lines)
        sections.append((title, start, stop))
    chunks: list[Chunk] = []
    for title, start, stop in sections:
        chunks.extend(_split_section(rel, title, lines, start, stop))
    return chunks


def load_chunks(docs_dir: Path) -> list[Chunk]:
    root = docs_dir.resolve().parent
    chunks: list[Chunk] = []
    for path in sorted(p for p in docs_dir.glob("*.md") if p.is_file()):
        rel = path.resolve().relative_to(root).as_posix()
        chunks.extend(chunk_file(path, rel))
    return chunks


class Retriever:
    def __init__(self, docs_dir: Path) -> None:
        self.docs_dir = docs_dir
        self.chunks = load_chunks(docs_dir)
        self._tokens = [tokenize(f"{chunk.title}\n{chunk.text}") for chunk in self.chunks]
        self._tf = [Counter(tokens) for tokens in self._tokens]
        self._len = [len(tokens) for tokens in self._tokens]
        total = sum(self._len)
        self._avgdl = (total / len(self._len)) if self._len else 0.0
        self.idf = self._compute_idf()

    def _compute_idf(self) -> dict[str, float]:
        df: Counter[str] = Counter()
        for tokens in self._tokens:
            df.update(set(tokens))
        n = len(self._tokens)
        return {token: math.log(1.0 + (n - freq + 0.5) / (freq + 0.5)) for token, freq in df.items()}

    def idf_weight(self, token: str) -> float:
        return self.idf.get(token, 0.0)

    def search(self, query: str, k: int) -> list[tuple[Chunk, float]]:
        if k <= 0 or not self.chunks:
            return []
        query_tokens = list(dict.fromkeys(tokenize(query)))
        if not query_tokens or self._avgdl <= 0.0:
            return []
        scores = np.zeros(len(self.chunks), dtype=np.float64)
        for token in query_tokens:
            idf = self.idf.get(token, 0.0)
            if idf == 0.0:
                continue
            for index, freqs in enumerate(self._tf):
                tf = freqs.get(token, 0)
                if tf == 0:
                    continue
                denom = tf + K1 * (1.0 - B + B * self._len[index] / self._avgdl)
                scores[index] += idf * (tf * (K1 + 1.0)) / denom
        if float(scores.max()) <= 0.0:
            return []
        found: list[tuple[Chunk, float]] = []
        for raw_index in np.argsort(-scores):
            index = int(raw_index)
            score = float(scores[index])
            if score <= 0.0:
                break
            found.append((self.chunks[index], score))
            if len(found) >= k:
                break
        return found
