"""Small, dependency-free text helpers used by the offline judges, metrics and generator."""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Iterable

STOPWORDS = frozenset(
    [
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
        "s",
        "t",
        "don",
        "ll",
        "re",
        "ve",
        "d",
        "m",
        "o",
        "y",
        "ain",
        "aren",
        "couldn",
        "didn",
        "doesn",
        "hadn",
        "hasn",
        "haven",
        "isn",
        "ma",
        "mightn",
        "mustn",
        "needn",
        "shan",
        "shouldn",
        "wasn",
        "weren",
        "won",
        "wouldn",
        "get",
        "got",
        "use",
        "used",
        "using",
        "via",
        "per",
        "please",
        "tell",
        "know",
        "let",
        "lets",
        "one",
        "ones",
        "every",
    ]
)

_WORD_RE = re.compile(r"[a-z0-9]+(?:[.,][0-9]+)*%?|\$[0-9][0-9.,]*", re.I)
_NUM_RE = re.compile(r"(?<![A-Za-z])\$?\d+(?:[.,]\d+)*%?")
_SENT_RE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(\[])|\n{2,}|\n(?=\s*[-*•]\s)")

NUMBER_WORDS = {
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

REFUSAL_RE = re.compile(
    r"\b(i (?:do not|don't|can't|cannot|couldn't|could not|am not able to|'m not able to|am unable to|'m unable to) "
    r"(?:know|find|help|answer|say|provide|assist|see)|i'm not sure|i am not sure|not (?:covered|mentioned|"
    r"specified|included|available|stated) in the (?:docs|documentation|context|provided)|no information "
    r"(?:about|on|regarding)|outside (?:the )?(?:scope|docs|documentation)|unable to (?:answer|help|find)|"
    r"can(?:no|')t (?:help|answer) with that|doesn't (?:say|mention|cover)|does not (?:say|mention|cover)|"
    r"there is no (?:mention|information)|i don't have (?:information|details|access))",
    re.I,
)


def stem(tok: str) -> str:
    if tok.isdigit() or len(tok) <= 3:
        return tok
    for suf in ("ations", "ation", "ings", "ing", "edly", "ies", "ied", "ed", "es", "ly", "s"):
        if tok.endswith(suf) and len(tok) - len(suf) >= 3:
            base = tok[: -len(suf)]
            if suf in ("ies", "ied"):
                base += "y"
            return base
    return tok


def norm_number(tok: str) -> str:
    t = tok.lower().replace(",", "").lstrip("$")
    t = NUMBER_WORDS.get(t, t)
    if re.fullmatch(r"\d+\.0+", t):
        t = t.split(".")[0]
    return t


def words(text: str) -> list[str]:
    return [w.lower() for w in _WORD_RE.findall(text)]


def content_tokens(text: str) -> list[str]:
    out = []
    for w in words(text):
        w = NUMBER_WORDS.get(w, w)
        if w in STOPWORDS:
            continue
        out.append(norm_number(w) if any(ch.isdigit() for ch in w) else stem(w))
    return out


def numbers(text: str) -> set[str]:
    found = {norm_number(m.group(0)) for m in _NUM_RE.finditer(text)}
    for w in words(text):
        if w in NUMBER_WORDS and w not in ("one",):
            found.add(NUMBER_WORDS[w])
    return {n.rstrip("%") for n in found if n}


def sentences(text: str) -> list[str]:
    text = re.sub(r"[ \t]+", " ", text.strip())
    parts = [p.strip(" -*•\n") for p in _SENT_RE.split(text)]
    return [p for p in parts if p and len(content_tokens(p)) > 0]


def coverage(claim: str, evidence: str | Iterable[str]) -> float:
    """Share of the claim's content tokens that appear in the evidence."""
    c = set(content_tokens(claim))
    if not c:
        return 1.0
    ev_text = evidence if isinstance(evidence, str) else " ".join(evidence)
    e = set(content_tokens(ev_text))
    return len(c & e) / len(c)


def is_refusal(text: str) -> bool:
    if not text.strip():
        return True
    head = " ".join(sentences(text)[:2]) or text
    return bool(REFUSAL_RE.search(head))


def tf_vector(text: str) -> Counter[str]:
    return Counter(content_tokens(text))


def cosine(a: Counter[str], b: Counter[str], idf: dict[str, float] | None = None) -> float:
    if not a or not b:
        return 0.0
    w = idf or {}
    dot = sum(a[t] * b[t] * w.get(t, 1.0) ** 2 for t in a.keys() & b.keys())
    na = math.sqrt(sum((v * w.get(t, 1.0)) ** 2 for t, v in a.items()))
    nb = math.sqrt(sum((v * w.get(t, 1.0)) ** 2 for t, v in b.items()))
    return dot / (na * nb) if na and nb else 0.0


def idf_weights(docs: list[str]) -> dict[str, float]:
    df: Counter[str] = Counter()
    for d in docs:
        df.update(set(content_tokens(d)))
    n = max(len(docs), 1)
    return {t: math.log((n + 1) / (c + 0.5)) + 1.0 for t, c in df.items()}
