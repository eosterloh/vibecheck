"""FastAPI surface for the Parcelpath docs assistant."""

from __future__ import annotations

import asyncio
import json
import os
import random
from collections.abc import AsyncIterator, Iterator

from fastapi import FastAPI
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from rag_app.answerer import Answerer
from rag_app.config import Settings
from rag_app.retriever import Chunk, Retriever


class AskIn(BaseModel):
    question: str


class SourceOut(BaseModel):
    id: str
    path: str
    title: str
    text: str


class AskOut(BaseModel):
    answer: str
    sources: list[SourceOut]
    model: str
    variant: dict[str, object]


def _model_name(settings: Settings, result_model: str | None = None) -> str:
    if result_model:
        return result_model
    kind = "small" if settings.model == "small" else "standard"
    return f"parcelpath-offline-{kind}"


def _sources(chunks: list[Chunk]) -> list[SourceOut]:
    return [SourceOut(id=chunk.id, path=chunk.path, title=chunk.title, text=chunk.text) for chunk in chunks]


def _rng(settings: Settings) -> random.Random:
    if settings.seed is None:
        return random.Random(int.from_bytes(os.urandom(16), "big"))
    return random.Random(settings.seed)


def _delay_s(settings: Settings, rng: random.Random) -> float:
    lo, hi = settings.latency_bounds_ms()
    return (rng.uniform(lo, hi) + settings.sleep_ms) / 1000.0


def _deltas(answer: str) -> Iterator[str]:
    words = answer.split(" ")
    if not words:
        return
    for index, word in enumerate(words):
        if index == len(words) - 1:
            yield word
        else:
            yield f"{word} "


def create_app(settings: Settings | None = None) -> FastAPI:
    resolved = settings if settings is not None else Settings.from_env()
    retriever = Retriever(resolved.docs_dir)
    answerer = Answerer(resolved, retriever, _rng(resolved))
    latency_rng = random.Random()
    api = FastAPI(title="Parcelpath docs assistant")

    @api.get("/health")
    async def health() -> dict[str, object]:
        return {"ok": True, "variant": resolved.variant(), "chunks": len(retriever.chunks)}

    @api.post("/ask")
    async def ask(body: AskIn) -> AskOut:
        delay = _delay_s(resolved, latency_rng)
        if delay > 0:
            await asyncio.sleep(delay)
        result = await answerer.answer_async(body.question)
        return AskOut(
            answer=result.answer,
            sources=_sources(result.chunks),
            model=_model_name(resolved, result.model),
            variant={**resolved.variant(), "backend": result.backend},
        )

    @api.post("/ask/stream")
    async def ask_stream(body: AskIn) -> StreamingResponse:
        delay = _delay_s(resolved, latency_rng)
        if delay > 0:
            await asyncio.sleep(delay)
        result = await answerer.answer_async(body.question)

        async def events() -> AsyncIterator[str]:
            for delta in _deltas(result.answer):
                yield f"data: {json.dumps({'delta': delta})}\n\n"
            payload = {"sources": [source.model_dump() for source in _sources(result.chunks)]}
            yield f"data: {json.dumps(payload)}\n\n"
            yield "data: [DONE]\n\n"

        return StreamingResponse(events(), media_type="text/event-stream")

    return api


app = create_app()
