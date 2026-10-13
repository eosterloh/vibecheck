"""Deterministic string similarity in ``[0, 1]``.

``cosine`` compares offline term-frequency vectors from :func:`evalcore.textutil.tf_vector`.
It does not use embeddings.
"""

from __future__ import annotations

import math
from collections import Counter

from rapidfuzz import fuzz

from ..textutil import cosine, tf_vector, words

# NLTK smoothing method 1: add this to the numerator of an n-gram precision whose match count is 0.
_BLEU_EPSILON = 0.1


class UnsupportedMetricError(ValueError):
    """``similarity`` was asked for a metric it does not implement."""


def similarity(metric: str, a: str, b: str) -> float:
    """Return similarity of ``a`` and ``b`` in ``[0, 1]``.

    Metrics: ``fuzzy_match`` (RapidFuzz ratio on stripped strings), ``bleu`` (sentence BLEU-4),
    ``rouge_l`` (token LCS F1), ``cosine`` (term-frequency cosine — no embeddings).

    Identical strings, including both empty, score ``1.0``. If exactly one side is empty, the score is ``0.0``.
    """
    if metric not in {"fuzzy_match", "bleu", "rouge_l", "cosine"}:
        raise UnsupportedMetricError(f"unsupported similarity metric: {metric}")
    if a == b:
        return 1.0
    if a == "" or b == "":
        return 0.0
    if metric == "fuzzy_match":
        score = _fuzzy(a, b)
    elif metric == "bleu":
        score = _bleu(a, b)
    elif metric == "rouge_l":
        score = _rouge_l(a, b)
    else:
        score = cosine(tf_vector(a), tf_vector(b))
    return _unit(score)


def rouge_n(a: str, b: str, n: int) -> float:
    """n-gram overlap F1 (beta = 1) of ``a`` against ``b``."""
    if n < 1:
        raise ValueError(f"n must be >= 1, got {n}")
    if a == b:
        return 1.0
    if a == "" or b == "":
        return 0.0
    left, right = _ngrams(words(a), n), _ngrams(words(b), n)
    if not left and not right:
        return 1.0
    if not left or not right:
        return 0.0
    overlap = sum(min(left[gram], right[gram]) for gram in left.keys() & right.keys())
    return _f_measure(overlap, sum(left.values()), sum(right.values()))


def _fuzzy(a: str, b: str) -> float:
    return float(fuzz.ratio(a.strip(), b.strip())) / 100.0


def _bleu(candidate: str, reference: str) -> float:
    """Sentence BLEU-4: uniform weights, add-epsilon smoothing, brevity penalty."""
    hyp, ref = words(candidate), words(reference)
    cand_len = len(hyp)
    if cand_len == 0:
        return 0.0
    log_sum = 0.0
    for n in range(1, 5):
        log_sum += math.log(_modified_precision(hyp, ref, n))
    return _brevity_penalty(cand_len, len(ref)) * math.exp(log_sum / 4.0)


def _modified_precision(hyp: list[str], ref: list[str], n: int) -> float:
    hyp_counts = _ngrams(hyp, n)
    if not hyp_counts:
        return _BLEU_EPSILON
    ref_counts = _ngrams(ref, n)
    overlap = sum(min(count, ref_counts[gram]) for gram, count in hyp_counts.items())
    denom = sum(hyp_counts.values())
    if overlap == 0:
        return _BLEU_EPSILON / denom
    return overlap / denom


def _brevity_penalty(candidate_len: int, reference_len: int) -> float:
    if candidate_len == 0:
        return 0.0
    if candidate_len > reference_len:
        return 1.0
    return math.exp(1.0 - reference_len / candidate_len)


def _rouge_l(a: str, b: str) -> float:
    left, right = words(a), words(b)
    if not left and not right:
        return 1.0
    if not left or not right:
        return 0.0
    return _f_measure(_lcs_len(left, right), len(left), len(right))


def _f_measure(overlap: float, left: int, right: int) -> float:
    """F-measure with beta = 1."""
    if left == 0 and right == 0:
        return 1.0
    if overlap <= 0.0 or left == 0 or right == 0:
        return 0.0
    precision = overlap / left
    recall = overlap / right
    return 2.0 * precision * recall / (precision + recall)


def _lcs_len(a: list[str], b: list[str]) -> int:
    prev = [0] * (len(b) + 1)
    for token in a:
        cur = [0] * (len(b) + 1)
        for j, other in enumerate(b, start=1):
            if token == other:
                cur[j] = prev[j - 1] + 1
            else:
                up = prev[j]
                left = cur[j - 1]
                cur[j] = up if up >= left else left
        prev = cur
    return prev[-1]


def _ngrams(tokens: list[str], n: int) -> Counter[tuple[str, ...]]:
    if n < 1 or len(tokens) < n:
        return Counter()
    return Counter(tuple(tokens[i : i + n]) for i in range(len(tokens) - n + 1))


def _unit(score: float) -> float:
    if score < 0.0:
        return 0.0
    if score > 1.0:
        return 1.0
    return score
