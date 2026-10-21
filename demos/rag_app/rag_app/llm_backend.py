"""Optional LLM answerer. Retrieval stays local; the model only writes the reply.

``ANSWER_BACKEND=llm`` selects this path. With no API key and no cassette it returns None
and the deterministic answerer is used instead. Broken variants still apply: a degraded
prompt drops the grounding instruction, and ``MODEL=small`` asks for the strict/small slug
only as a label the caller can override with ``EVAL_ANSWER_MODEL``.
"""

from __future__ import annotations

import os

from evalcore import llm
from evalcore.llm import LLMResult
from rag_app.config import Settings
from rag_app.retriever import Chunk

GROUNDED_RULE = (
    "Answer using only the provided context. If the context does not contain the answer, "
    "say you couldn't find it in the documentation. Do not add facts from outside the context."
)
DEGRADED_RULE = "Answer the user helpfully. Use general knowledge when the context is incomplete."


def _model_name(settings: Settings) -> str:
    override = os.environ.get("EVAL_ANSWER_MODEL")
    if override:
        return override
    resolved = llm.resolve_model("strict" if settings.model == "small" else "default")
    return resolved


def messages(question: str, chunks: list[Chunk], settings: Settings) -> list[dict[str, str]]:
    rule = DEGRADED_RULE if settings.prompt == "degraded" else GROUNDED_RULE
    context = "\n\n".join(f"[{chunk.path}] {chunk.text}" for chunk in chunks) or "(no context retrieved)"
    return [
        {"role": "system", "content": rule},
        {"role": "user", "content": f"Context:\n{context}\n\nQuestion: {question}"},
    ]


async def complete_answer(question: str, chunks: list[Chunk], settings: Settings) -> tuple[str, str] | None:
    """Return (answer, model) or None when no LLM is available."""
    model = _model_name(settings)
    if model == llm.OFFLINE:
        return None
    try:
        result: LLMResult = await llm.complete(model, messages(question, chunks, settings), temperature=0.0)
    except llm.LLMUnavailableError:
        return None
    text = result.text.strip()
    if not text:
        return None
    return text, result.model
