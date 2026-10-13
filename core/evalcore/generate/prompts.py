"""Versioned prompts for LLM synthesis, paraphrases, and quality checks."""

from __future__ import annotations

PROMPT_VERSION = "gen-v1"

_JSON_ONLY = "Respond with a single JSON object and no markdown fences."


def _system(task: str) -> str:
    return f"Prompt version {PROMPT_VERSION}. {task} {_JSON_ONLY}"


def synth_messages(*, title: str, source_id: str, text: str) -> list[dict[str, str]]:
    return [
        {
            "role": "system",
            "content": _system(
                "Write one evaluation question that a reader can answer using only the documentation chunk. "
                'Return {"question": string, "answer": string}. '
                "The answer must be a short extractive sentence copied from the chunk. "
                "The question must not copy the answer verbatim."
            ),
        },
        {
            "role": "user",
            "content": f"Section: {title}\nSource: {source_id}\n\n{text}",
        },
    ]


def multihop_messages(
    *,
    title_a: str,
    source_a: str,
    text_a: str,
    title_b: str,
    source_b: str,
    text_b: str,
) -> list[dict[str, str]]:
    return [
        {
            "role": "system",
            "content": _system(
                "Write one question that requires BOTH documentation chunks to answer. "
                'Return {"question": string, "answer": string}. '
                "The answer must use facts from both chunks and must not introduce outside knowledge."
            ),
        },
        {
            "role": "user",
            "content": (
                f"Chunk A ({title_a}, {source_a}):\n{text_a}\n\nChunk B ({title_b}, {source_b}):\n{text_b}"
            ),
        },
    ]


def paraphrase_messages(question: str) -> list[dict[str, str]]:
    return [
        {
            "role": "system",
            "content": _system(
                "Rewrite the user question twice without changing its meaning. "
                'Return {"paraphrases": [string, string]}. Each paraphrase must end with a question mark.'
            ),
        },
        {"role": "user", "content": question},
    ]


def reference_messages(question: str, chunks: list[tuple[str, str, str]]) -> list[dict[str, str]]:
    blocks = [f"Source: {source_id}\nSection: {title}\n{text}" for source_id, title, text in chunks]
    joined = "\n\n".join(blocks)
    return [
        {
            "role": "system",
            "content": _system(
                "Answer the question using only the documentation chunks. "
                'Return {"answer": string, "source_ids": [string]}. '
                "The answer must be one or two sentences grounded in the chunks. "
                "source_ids lists only the chunk ids that support the answer. "
                'If the chunks do not support an answer, return {"answer": "", "source_ids": []}.'
            ),
        },
        {"role": "user", "content": f"Question: {question}\n\n{joined}"},
    ]


def oos_messages(titles: list[str], k: int) -> list[dict[str, str]]:
    listing = ", ".join(titles) if titles else "(no sections)"
    return [
        {
            "role": "system",
            "content": _system(
                f"Write {k} questions a user might ask that sound adjacent to this product "
                "but that the documentation cannot answer. "
                'Return {"questions": [string, ...]}. '
                "Each question must end with a question mark and must not be answerable from the docs."
            ),
        },
        {"role": "user", "content": f"Documentation sections: {listing}"},
    ]


def quality_messages(
    *, question: str, reference: str | None, evidence: str, origin: str
) -> list[dict[str, str]]:
    return [
        {
            "role": "system",
            "content": _system(
                "Judge an evaluation question. "
                'Return {"answerable": boolean, "unambiguous": boolean, "nontrivial": boolean}. '
                "answerable means the cited evidence supports the reference. "
                "unambiguous means the question does not depend on an unresolved pronoun. "
                "nontrivial means the question is specific enough to grade. "
                "Out-of-scope questions are unambiguous and nontrivial when they clearly ask for something "
                "the evidence does not cover."
            ),
        },
        {
            "role": "user",
            "content": (
                f"Origin: {origin}\nQuestion: {question}\n"
                f"Reference: {reference or ''}\n\nEvidence:\n{evidence}"
            ),
        },
    ]
