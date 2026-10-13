"""Offline generation quality on the Parcelpath demo docs."""

from __future__ import annotations

from evalcore.generate import chunk_files, generate_cases, load_docs, load_seeds
from evalcore.generate.synth import grammar_ok
from evalcore.textutil import content_tokens

_BANNED = (
    "documentation say about",
    "Can you clarify What",
    "Quick question: What",
    " if the ",
    "below",
    "above",
)


def test_demo_docs_suite_is_reviewable() -> None:
    docs = chunk_files(load_docs(["demos/rag_app/docs"]))
    seeds = load_seeds("demos/seeds.txt")
    cases, _report = generate_cases(docs, seeds, 40, seed=7, backend="offline")
    again, _again = generate_cases(docs, seeds, 40, seed=7, backend="offline")
    assert [case.model_dump() for case in cases] == [case.model_dump() for case in again]
    assert 30 <= len(cases) <= 60
    assert len({case.id for case in cases}) == len(cases)
    docs_by_id = {doc.id: doc for doc in docs}
    for case in cases:
        assert case.input.endswith("?")
        assert grammar_ok(case.input, case.reference)
        for needle in _BANNED:
            assert needle not in case.input
        if case.expect != "answer":
            continue
        assert case.reference
        assert case.sources
        evidence = "\n".join(docs_by_id[source].text for source in case.sources if source in docs_by_id)
        assert set(content_tokens(case.reference)) & set(content_tokens(evidence))
    tracking = next(
        case for case in cases if case.origin == "seed" and "tracking events" in case.input.lower()
    )
    assert tracking.reference is not None
    assert "18 months" in tracking.reference
    assert sum(1 for case in cases if case.expect == "refuse") >= 3
    multihop = [case for case in cases if case.origin == "generated_multihop"]
    assert len(multihop) >= 3
    for case in multihop:
        assert ", and " in case.input
        assert len(case.sources) == 2 and case.sources[0] != case.sources[1]
