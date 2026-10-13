"""Tests for dedupe and the offline quality filter."""

from __future__ import annotations

import math

import pytest

from evalcore.generate.docs import Doc
from evalcore.generate.filter import dedup, embed_questions, quality_filter
from evalcore.models import Case

_DOC = Doc(
    id="storage.md#L1-L3",
    path="storage.md",
    text="Harborbind stores fourteen amber bottles on each wooden shelf in the loft.",
    line_start=1,
    line_end=3,
    title="Storage",
)
_DOCS = {_DOC.id: _DOC}


def _case(case_id: str, question: str, reference: str | None = None, **kwargs: object) -> Case:
    data: dict[str, object] = {
        "id": case_id,
        "input": question,
        "reference": reference if reference is not None else _DOC.text,
        "sources": [_DOC.id],
        "origin": "generated",
    }
    data.update(kwargs)
    return Case.model_validate(data)


def test_dedup_drops_later_near_duplicate() -> None:
    cases = [
        Case(id="keep", input="How do I reset the wick trimmer?"),
        Case(id="drop", input="How do I reset the wick trimmer please?"),
        Case(id="other", input="What is the weather in Lisbon tomorrow?"),
    ]
    kept, dropped = dedup(cases)
    assert [case.id for case in kept] == ["keep", "other"]
    assert len(dropped) == 1
    assert dropped[0][0].id == "drop"
    assert "near-duplicate" in dropped[0][1]


def test_dedup_threshold_is_strict_and_embeddings_work() -> None:
    cases = [
        Case(id="a", input="alpha question here now"),
        Case(id="b", input="beta question here now"),
    ]
    orthogonal = [[1.0, 0.0], [0.9, math.sqrt(1 - 0.81)]]
    kept, dropped = dedup(cases, threshold=0.9, embeddings=orthogonal)
    assert [case.id for case in kept] == ["a", "b"]
    assert dropped == []
    identical = [[1.0, 0.0], [1.0, 0.0]]
    kept, dropped = dedup(cases, threshold=0.9, embeddings=identical)
    assert [case.id for case in kept] == ["a"]
    assert dropped[0][0].id == "b"


def test_quality_filter_drops_each_bad_pattern() -> None:
    good = _case("good", "What is the Harborbind shelf price?")
    no_mark = _case("mark", "Where do the amber bottles go")
    short = _case("short", "Why now?")
    pronoun = _case("pronoun", "This shelf holds the spare bottles?")
    tiny_ref = _case("tiny", "Where do the amber bottles go?", reference="Yes.")
    uncovered = _case(
        "cover",
        "Where do the amber bottles go?",
        reference="Zebras graze across the open savanna every single evening.",
    )
    copied = _case(
        "copy",
        "Harborbind stores fourteen amber bottles on each wooden shelf in the loft?",
    )
    cases = [good, no_mark, short, pronoun, tiny_ref, uncovered, copied]
    kept, dropped = quality_filter(cases, _DOCS, synth_backend="offline", model="offline")
    assert [case.id for case in kept] == ["good"]
    reasons = {case.id: reason for case, reason in dropped}
    assert "question mark" in reasons["mark"]
    assert "4 words" in reasons["short"]
    assert "pronoun" in reasons["pronoun"]
    assert "3 content tokens" in reasons["tiny"]
    assert "coverage" in reasons["cover"]
    assert "90%" in reasons["copy"]


def test_quality_filter_skips_reference_checks_for_seed_and_oos() -> None:
    seed = Case(
        id="seed",
        input="How do I export a monthly sales report?",
        reference="No",
        origin="seed",
        sources=[_DOC.id],
    )
    oos = Case(
        id="oos",
        input="What is the weather in Lisbon tomorrow?",
        reference=None,
        origin="out_of_scope",
        expect="refuse",
    )
    kept, dropped = quality_filter([seed, oos], _DOCS, synth_backend="offline", model="offline")
    assert dropped == []
    assert [case.id for case in kept] == ["seed", "oos"]


async def test_embed_questions_without_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("evalcore.generate.filter.embedding_model", lambda: "offline")
    result = await embed_questions([Case(id="a", input="How many wicks fit in a vessel?")])
    assert result is None
