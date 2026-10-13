"""Tests for seed expansion, out-of-scope cases, and suite generation."""

from __future__ import annotations

import random
from pathlib import Path

from evalcore.generate import (
    Doc,
    GenerationReport,
    Generator,
    SourceFile,
    SuiteGenerator,
    chunk_files,
    generate_cases,
    load_docs,
    load_seeds,
)
from evalcore.generate.seeds import expand_seeds, out_of_scope
from evalcore.textutil import cosine, idf_weights, tf_vector

FIXTURES = Path(__file__).parent / "fixtures" / "docs"
SEED = "How do I export a monthly sales report?"


def _docs() -> list[Doc]:
    return chunk_files(load_docs([FIXTURES], root=FIXTURES))


def test_public_exports() -> None:
    assert issubclass(SuiteGenerator, object)
    assert callable(load_docs)
    assert callable(chunk_files)
    assert callable(generate_cases)
    assert callable(load_seeds)
    suite = SuiteGenerator(backend="offline")
    assert isinstance(suite, Generator)
    names = {Doc, SourceFile, GenerationReport, SuiteGenerator}
    assert len(names) == 4


def test_load_seeds_txt_jsonl_csv(tmp_path: Path) -> None:
    text_path = tmp_path / "seeds.txt"
    text_path.write_text("# comment\n\nHow do I export a monthly sales report?\n", encoding="utf-8")
    jsonl_path = tmp_path / "seeds.jsonl"
    jsonl_path.write_text('{"input": "Can I archive a formula?"}\n\n', encoding="utf-8")
    csv_path = tmp_path / "seeds.csv"
    csv_path.write_text("query,note\nWhere is the cure room?\n", encoding="utf-8")
    assert load_seeds(text_path) == [SEED]
    assert load_seeds(jsonl_path) == ["Can I archive a formula?"]
    assert load_seeds(csv_path) == ["Where is the cure room?"]


def test_expand_seeds_supported_and_unsupported() -> None:
    docs = _docs()
    cases = expand_seeds([SEED], docs, synth_backend="offline", model="offline", rng=random.Random(7))
    assert len(cases) == 3
    assert [case.origin for case in cases] == ["seed", "seed_paraphrase", "seed_paraphrase"]
    assert cases[0].input == SEED
    for case in cases:
        assert case.reference
        assert case.sources
        assert "export" in case.reference.lower() or "report" in case.reference.lower()
    assert len({case.input for case in cases}) == 3
    again = expand_seeds([SEED], docs, synth_backend="offline", model="offline", rng=random.Random(7))
    assert [case.model_dump() for case in cases] == [case.model_dump() for case in again]

    missing = expand_seeds(
        ["Which astronaut piloted the zircon teacup?"],
        docs,
        synth_backend="offline",
        model="offline",
        rng=random.Random(1),
    )
    assert len(missing) == 1
    assert missing[0].reference is None
    assert missing[0].meta.get("unsupported") is True
    assert missing[0].origin == "seed"


def test_out_of_scope_cases_are_dissimilar() -> None:
    docs = _docs()
    cases = out_of_scope(docs, 6, synth_backend="offline", model="offline", rng=random.Random(3))
    assert len(cases) == 6
    idf = idf_weights([doc.text for doc in docs])
    for case in cases:
        assert case.expect == "refuse"
        assert case.origin == "out_of_scope"
        assert case.reference is None
        assert case.input.endswith("?")
        similarity = max(cosine(tf_vector(case.input), tf_vector(doc.text), idf) for doc in docs)
        assert similarity < 0.2
    again = out_of_scope(docs, 6, synth_backend="offline", model="offline", rng=random.Random(3))
    assert [case.model_dump() for case in cases] == [case.model_dump() for case in again]


def test_generate_cases_offline_is_deterministic_and_balanced() -> None:
    docs = _docs()
    cases, report = generate_cases(docs, [SEED], n=40, seed=7, backend="offline")
    again, _report = generate_cases(docs, [SEED], n=40, seed=7, backend="offline")
    assert [case.model_dump() for case in cases] == [case.model_dump() for case in again]
    assert 30 <= len(cases) <= 60
    assert report.n_final == len(cases)
    assert report.n_requested == 40
    assert report.generator == "offline"
    assert report.gen_model == "offline"
    assert report.prompt_version == "gen-v1"
    assert report.seed == 7
    assert report.cost_usd == 0
    assert report.dropped_dedup + report.dropped_quality == len(report.dropped)
    produced = report.seeds + report.paraphrases + report.synthesized + report.out_of_scope
    assert produced >= report.n_final
    assert len({case.id for case in cases}) == len(cases)
    assert all(len(case.id) <= 48 for case in cases)
    assert all(case.input.endswith("?") for case in cases)
    refuses = [case for case in cases if case.expect == "refuse"]
    assert refuses
    assert all(case.origin == "out_of_scope" and case.reference is None for case in refuses)
    assert abs(len(refuses) / len(cases) - 0.10) <= 0.08
    assert any(case.origin == "seed" and case.input == SEED for case in cases)
    assert all(case.reference for case in cases if case.expect == "answer")
    meta = report.to_meta()
    assert meta["generator"] == "offline@gen-v1"
    assert meta["gen_model"] == "offline"
    assert meta["prompt_version"] == "gen-v1"
    assert meta["seed"] == 7
    assert len(meta["created"]) == 10

    suite = SuiteGenerator(backend="offline")
    wrapped = suite.generate(docs, [SEED], 40, seed=7)
    assert [case.model_dump() for case in wrapped] == [case.model_dump() for case in cases]
    assert suite.last_report is not None
    assert suite.last_report.n_final == len(wrapped)
    assert suite.name == "suite"


def test_generate_cases_clamps_and_does_not_pad() -> None:
    tiny = [
        Doc(
            id="t.md#L1-L1",
            path="t.md",
            text="A spilled wax batch can be discarded within 48 hours.",
            line_start=1,
            line_end=1,
            title="Safety",
        )
    ]
    cases, report = generate_cases(tiny, [], n=5, seed=1, backend="offline")
    assert report.n_requested == 5
    assert any("clamped" in note for note in report.notes)
    assert any("supported" in note for note in report.notes)
    assert len(cases) < 30
    assert len(cases) == report.n_final
