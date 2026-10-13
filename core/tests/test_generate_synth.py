"""Tests for offline synthesis and the ragas availability guard."""

from __future__ import annotations

import random
from pathlib import Path

import pytest

from evalcore.generate.docs import Doc, chunk_files, load_docs
from evalcore.generate.filter import quality_filter
from evalcore.generate.synth import GeneratorUnavailableError, LLMSynth, OfflineSynth, RagasSynth
from evalcore.llm import LLMResult
from evalcore.models import Case
from evalcore.textutil import content_tokens

FIXTURES = Path(__file__).parent / "fixtures" / "docs"


def _docs() -> list[Doc]:
    return chunk_files(load_docs([FIXTURES], root=FIXTURES))


def test_offline_synth_questions_are_grounded() -> None:
    docs = _docs()
    first = OfflineSynth().synthesize(docs, 20, random.Random(0))
    second = OfflineSynth().synthesize(docs, 20, random.Random(0))
    assert [case.model_dump() for case in first] == [case.model_dump() for case in second]
    assert first
    for case in first:
        assert case.input.endswith("?")
        assert len(case.input.split()) >= 4
        assert case.reference
        assert case.sources
        assert case.origin == "generated"
        assert len(case.id) <= 48
        shared = set(content_tokens(case.reference)) & set(content_tokens(case.input))
        assert shared
        first_sentence = case.reference.split(". ")[0]
        assert first_sentence not in case.input
    kept, dropped = quality_filter(
        first, {doc.id: doc for doc in docs}, synth_backend="offline", model="offline"
    )
    assert dropped == []
    assert len(kept) == len(first)


def test_offline_synth_within_template_and_continuation() -> None:
    doc = Doc(
        id="safety.md#L1-L2",
        path="safety.md",
        text=(
            "A spilled wax batch can be discarded within 48 hours. "
            "It cannot be repoured after that window closes for the atelier."
        ),
        line_start=1,
        line_end=2,
        title="Safety",
    )
    cases = OfflineSynth().synthesize([doc], 5, random.Random(1))
    assert len(cases) == 1
    case = cases[0]
    assert case.input == "Within what time can a spilled wax batch be discarded?"
    assert case.reference is not None
    assert "48 hours" in case.reference
    assert "repoured" in case.reference
    assert case.sources == [doc.id]
    assert case.origin == "generated"
    assert "48" not in case.input


def test_ragas_missing_raises() -> None:
    with pytest.raises(GeneratorUnavailableError, match="ragas is not installed"):
        RagasSynth("default").synthesize([], 1, random.Random(0))


def test_llm_synth_maps_json_and_cost(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = {"n": 0}

    async def fake_complete_json(
        model: str, messages: list[dict[str, str]], **kwargs: object
    ) -> tuple[dict[str, str], LLMResult]:
        del kwargs
        calls["n"] += 1
        assert model == "test-model"
        assert any("gen-v1" in message["content"] for message in messages)
        return (
            {
                "question": f"How many vessels are allowed in batch {calls['n']}?",
                "answer": "Four vessels are allowed.",
            },
            LLMResult(text="{}", model=model, cost_usd=0.02),
        )

    monkeypatch.setattr("evalcore.generate.synth.complete_json", fake_complete_json)
    docs = [
        Doc(
            id="a.md#L1-L1",
            path="a.md",
            text="Four vessels are allowed.",
            line_start=1,
            line_end=1,
            title="Studio",
        ),
        Doc(
            id="a.md#L2-L2",
            path="a.md",
            text="Labels print quickly.",
            line_start=2,
            line_end=2,
            title="Labels",
        ),
    ]
    synth = LLMSynth("test-model", multi_hop=True)
    cases = synth.synthesize(docs, 1, random.Random(0))
    assert len(cases) == 1
    assert cases[0].origin == "generated_multihop"
    assert set(cases[0].sources) == {"a.md#L1-L1", "a.md#L2-L2"}
    assert cases[0].reference == "Four vessels are allowed."
    assert synth.cost_usd == pytest.approx(0.02)


async def test_llm_synth_from_running_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_complete_json(
        model: str, messages: list[dict[str, str]], **kwargs: object
    ) -> tuple[dict[str, str], LLMResult]:
        del model, messages, kwargs
        return (
            {"question": "What is the cure window?", "answer": "The cure window is 14 days."},
            LLMResult(text="{}", model="m", cost_usd=0.0),
        )

    monkeypatch.setattr("evalcore.generate.synth.complete_json", fake_complete_json)
    doc = Doc(
        id="a.md#L1-L1",
        path="a.md",
        text="The cure window is 14 days.",
        line_start=1,
        line_end=1,
        title="Cure",
    )
    cases = LLMSynth("m").synthesize([doc], 1, random.Random(0))
    assert cases[0].input.endswith("?")
    assert isinstance(cases[0], Case)
