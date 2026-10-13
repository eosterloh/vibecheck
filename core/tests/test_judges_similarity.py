from __future__ import annotations

import pytest

from evalcore.judges.similarity import UnsupportedMetricError, rouge_n, similarity

_METRICS = ("fuzzy_match", "bleu", "rouge_l", "cosine")


@pytest.mark.parametrize("metric", _METRICS)
def test_identical_and_empty(metric: str) -> None:
    assert similarity(metric, "Hello World", "Hello World") == 1.0
    assert similarity(metric, "", "") == 1.0
    assert similarity(metric, "", "Hello") == 0.0
    assert similarity(metric, "Hello", "") == 0.0


def test_unknown_metric() -> None:
    with pytest.raises(UnsupportedMetricError, match="unsupported similarity metric"):
        similarity("jaccard", "a", "a")
    with pytest.raises(ValueError):
        similarity("jaccard", "a", "b")


def test_fuzzy_match_strips_and_scales() -> None:
    assert similarity("fuzzy_match", "  Hello ", "Hello") == 1.0
    assert similarity("fuzzy_match", "abcdef", "uvwxyz") == 0.0


def test_disjoint_strings_score_below_0_2() -> None:
    for metric in _METRICS:
        assert similarity(metric, "abcdef", "uvwxyz") < 0.2


def test_bleu_and_rouge_l_hand_example() -> None:
    # candidate "a b c", reference "a b d" — equal length, so the brevity penalty is 1.
    # unigram overlap 2/3, bigram overlap 1/2.
    # trigram overlap 0/1 and no 4-grams: add-epsilon (0.1) precisions.
    # BLEU-4 = ((2/3) * (1/2) * 0.1 * 0.1) ** 0.25 = 300 ** -0.25.
    assert similarity("bleu", "a b c", "a b d") == pytest.approx(300**-0.25)
    # LCS is [a, b] (length 2). P = R = 2/3, so F1 at beta=1 is 2/3.
    assert similarity("rouge_l", "a b c", "a b d") == pytest.approx(2 / 3)
    assert rouge_n("a b c", "a b d", 1) == pytest.approx(2 / 3)
    assert rouge_n("a b c", "a b d", 2) == pytest.approx(1 / 2)
    assert rouge_n("a b c", "a b d", 3) == 0.0


def test_cosine_is_term_frequency_of_shared_terms() -> None:
    # {alpha, beta, gamma} vs {alpha, beta, delta}: dot 2, norms sqrt(3), cosine 2/3.
    assert similarity("cosine", "alpha beta gamma", "alpha beta delta") == pytest.approx(2 / 3)
    assert similarity("cosine", "alpha beta", "delta gamma") == 0.0
    doc = (similarity.__doc__ or "").lower()
    assert "no embeddings" in doc


def test_rouge_n_rejects_non_positive_order() -> None:
    with pytest.raises(ValueError, match="n must be >= 1"):
        rouge_n("a b", "a b", 0)
