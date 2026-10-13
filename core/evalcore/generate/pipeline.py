"""Orchestrate seed expansion, synthesis, filtering, and stratified selection."""

from __future__ import annotations

import random
import time
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from ..llm import OFFLINE, resolve_model
from ..models import Case
from .docs import Doc
from .filter import dedup, embed_questions, quality_filter
from .prompts import PROMPT_VERSION
from .seeds import expand_seeds, out_of_scope
from .synth import (
    LLMSynth,
    OfflineSynth,
    QuestionSynth,
    RagasSynth,
    assign_ids,
    compose_multihop,
    run_sync,
)

_SEED_ORIGINS = frozenset({"seed", "seed_paraphrase"})
# Share of generated slots reserved for multi-hop questions (Ragas' default mix is ~50%).
_MULTIHOP_FRACTION = 0.25


@dataclass
class GenerationReport:
    generator: str
    gen_model: str
    prompt_version: str
    seed: int
    n_requested: int
    n_final: int
    synthesized: int = 0
    seeds: int = 0
    paraphrases: int = 0
    out_of_scope: int = 0
    dropped_dedup: int = 0
    dropped_quality: int = 0
    dropped: list[tuple[str, str]] = field(default_factory=list)
    cost_usd: float = 0.0
    wall_time_s: float = 0.0
    notes: list[str] = field(default_factory=list)

    def to_meta(self) -> dict[str, Any]:
        return {
            "generator": f"{self.generator}@{PROMPT_VERSION}",
            "gen_model": self.gen_model,
            "prompt_version": self.prompt_version,
            "seed": self.seed,
            "created": date.today().isoformat(),
        }


def generate_cases(
    docs: list[Doc],
    seeds: list[str],
    n: int = 40,
    *,
    seed: int = 7,
    backend: str = "auto",
    model: str = "default",
    oos_fraction: float = 0.10,
) -> tuple[list[Case], GenerationReport]:
    """Build a deterministic eval slice from docs and optional seed questions.

    ``n`` is clamped to 30–60. Seed cases are kept first, about ``oos_fraction`` of the
    target are refusals, and the rest are synthesized with 3× over-generation before
    dedupe, quality filtering, and round-robin balance by source path and origin.
    """
    started = time.perf_counter()
    notes: list[str] = []
    requested = n
    if n < 30:
        n = 30
        notes.append(f"clamped n from {requested} to 30")
    elif n > 60:
        n = 60
        notes.append(f"clamped n from {requested} to 60")

    resolved = _resolve_backend(backend, model)
    gen_model = "offline" if resolved == "offline" else resolve_model(model)
    rng = random.Random(seed)
    costs: list[float] = []

    n_oos = max(1, round(n * oos_fraction))
    seed_cases = expand_seeds(seeds, docs, synth_backend=resolved, model=gen_model, rng=rng, cost_sink=costs)
    oos_cases = out_of_scope(docs, n_oos, synth_backend=resolved, model=gen_model, rng=rng, cost_sink=costs)
    n_seed = sum(1 for case in seed_cases if case.origin == "seed")
    n_para = sum(1 for case in seed_cases if case.origin == "seed_paraphrase")
    synth_target = max(0, n - n_oos - len(seed_cases))
    overgen = synth_target * 3

    synth = _make_synth(resolved, gen_model)
    synthesized: list[Case] = []
    if overgen > 0 and docs:
        synthesized = synth.synthesize(docs, overgen, rng)

    combined = assign_ids([*seed_cases, *oos_cases, *synthesized])
    embeddings = None
    if resolved == "llm" and combined:
        embeddings = run_sync(lambda: embed_questions(combined))
    kept, dedup_dropped = dedup(combined, embeddings=embeddings)
    kept, quality_dropped = quality_filter(
        kept, {doc.id: doc for doc in docs}, synth_backend=resolved, model=gen_model, cost_sink=costs
    )
    if resolved == "offline":
        singles = [case for case in kept if case.origin == "generated"]
        multi = compose_multihop(singles, round(synth_target * _MULTIHOP_FRACTION), random.Random(seed + 1))
        kept = assign_ids([*kept, *multi])
    final = _select(kept, n, n_oos, random.Random(seed))
    if len(final) < n:
        notes.append(f"docs supported {len(final)} of {n} requested cases")

    dropped = [(case.id, reason) for case, reason in dedup_dropped]
    dropped.extend((case.id, reason) for case, reason in quality_dropped)
    report = GenerationReport(
        generator=resolved,
        gen_model=gen_model,
        prompt_version=PROMPT_VERSION,
        seed=seed,
        n_requested=requested,
        n_final=len(final),
        synthesized=len(synthesized),
        seeds=n_seed,
        paraphrases=n_para,
        out_of_scope=len(oos_cases),
        dropped_dedup=len(dedup_dropped),
        dropped_quality=len(quality_dropped),
        dropped=dropped,
        cost_usd=synth.cost_usd + sum(costs),
        wall_time_s=time.perf_counter() - started,
        notes=notes,
    )
    return final, report


class SuiteGenerator:
    """Generator that records the last :class:`GenerationReport` on the instance."""

    name = "suite"

    def __init__(self, *, backend: str = "auto", model: str = "default", oos_fraction: float = 0.10) -> None:
        self.backend = backend
        self.model = model
        self.oos_fraction = oos_fraction
        self.last_report: GenerationReport | None = None

    def generate(self, docs: list[Doc], seeds: list[str], n: int, *, seed: int) -> list[Case]:
        cases, report = generate_cases(
            docs,
            seeds,
            n,
            seed=seed,
            backend=self.backend,
            model=self.model,
            oos_fraction=self.oos_fraction,
        )
        self.last_report = report
        return cases


def _resolve_backend(backend: str, model: str) -> str:
    if backend == "auto":
        return "offline" if resolve_model(model) == OFFLINE else "llm"
    if backend not in {"offline", "llm", "ragas"}:
        raise ValueError(f"unknown generator backend {backend!r}")
    return backend


def _make_synth(backend: str, model: str) -> QuestionSynth:
    if backend == "offline":
        return OfflineSynth()
    if backend == "llm":
        return LLMSynth(model)
    return RagasSynth(model)


def _source_path(case: Case) -> str:
    if not case.sources:
        return ""
    return case.sources[0].split("#", 1)[0]


def _round_robin(cases: list[Case], k: int, rng: random.Random) -> list[Case]:
    if k <= 0 or not cases:
        return []
    groups: dict[tuple[str, str], list[Case]] = defaultdict(list)
    for case in cases:
        groups[(_source_path(case), case.origin)].append(case)
    keys = sorted(groups)
    for key in keys:
        rng.shuffle(groups[key])
    picked: list[Case] = []
    while len(picked) < k and any(groups[key] for key in keys):
        for key in keys:
            bucket = groups[key]
            if bucket and len(picked) < k:
                picked.append(bucket.pop())
    return picked


def _select(cases: list[Case], n: int, oos_target: int, rng: random.Random) -> list[Case]:
    seeds = [case for case in cases if case.origin in _SEED_ORIGINS]
    oos = [case for case in cases if case.origin == "out_of_scope"]
    generated = [case for case in cases if case.origin not in _SEED_ORIGINS and case.origin != "out_of_scope"]
    oos_pick = oos[: min(len(oos), max(oos_target, 0), n)]
    room = n - len(oos_pick)
    seed_pick = seeds[: max(room, 0)]
    room -= len(seed_pick)
    multi = [case for case in generated if case.origin == "generated_multihop"]
    single = [case for case in generated if case.origin != "generated_multihop"]
    multi_pick = multi[: min(len(multi), round(max(room, 0) * _MULTIHOP_FRACTION))]
    single_pick = _round_robin(single, room - len(multi_pick), rng)
    short = room - len(multi_pick) - len(single_pick)
    if short > 0:
        multi_pick += multi[len(multi_pick) : len(multi_pick) + short]
    return seed_pick + oos_pick + single_pick + multi_pick
