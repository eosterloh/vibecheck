"""Synthesize evaluation cases from documentation chunks."""

from __future__ import annotations

import asyncio
import random
import re
import threading
from collections import defaultdict
from collections.abc import Callable, Coroutine, Sequence
from typing import Any, Protocol, runtime_checkable

from ..llm import LLMError, complete_json
from ..models import Case
from ..textutil import STOPWORDS, content_tokens, sentences
from .docs import Doc
from .prompts import multihop_messages, synth_messages

_PRONOUN_START = re.compile(r"^(it|this|these|those|they|that|he|she|their|its|such)\b", re.I)
_AMBIGUOUS = frozenset({"it", "this", "they", "that"})
_MODAL_RE = re.compile(
    r"\b(can|must|will|is|are|supports|includes|requires|allows|supported|included|required|allowed)\b",
    re.I,
)
_NUMBER_RE = re.compile(r"\$\s?\d|\b\d+(?:[.,]\d+)?%?\b")
_DURATION_RE = re.compile(
    r"\b\d+\s*(?:business\s+)?(?:day|hour|minute|second|week|month|year)s?\b",
    re.I,
)
_LIMIT_RE = re.compile(r"\b(limit|maximum|minimum|up to|at least)\b", re.I)
_DUR = r"\d+(?:\.\d+)?\s*(?:business\s+)?(?:second|minute|hour|day|week|month|year)s?"
_CODE_RE = re.compile(r"`[^`]+`|\b(?:GET|POST|PUT|PATCH|DELETE)\s+/\S+|\b[\w.-]+/[\w./{}-]+")
_EXTRA_FUNCTION = frozenset(
    {
        "within",
        "via",
        "onto",
        "across",
        "without",
        "around",
        "along",
        "many",
        "much",
        "often",
        "long",
        "quickly",
        "several",
    }
)
_BAD_OPEN = re.compile(r"^what (?:is if|are most|is most|are if)\b", re.I)
_DEICTIC_Q = re.compile(r"\b(below|above|following)\b", re.I)
_DOES_AGREE = re.compile(
    r"\bdoes\b(?:\s+\w+){0,12}\s+(?:finishes|happens|answers|replies|lasts|takes|costs|includes|"
    r"requires|supports|allows|locks|pays|keeps|stores|sends|receives|expires|syncs|fails|returns|"
    r"limits|disables|issues|retains|rotates|goes|has)\b",
    re.I,
)
_VERB_BASES = frozenset(
    {
        "accept",
        "acknowledge",
        "allow",
        "answer",
        "apply",
        "approve",
        "archive",
        "arrive",
        "attach",
        "bill",
        "box",
        "charge",
        "confirm",
        "connect",
        "cost",
        "cover",
        "create",
        "credit",
        "declare",
        "delete",
        "deliver",
        "disable",
        "discard",
        "download",
        "edit",
        "email",
        "enable",
        "expire",
        "export",
        "fail",
        "finish",
        "hold",
        "include",
        "install",
        "issue",
        "keep",
        "last",
        "leave",
        "limit",
        "lock",
        "lose",
        "make",
        "move",
        "open",
        "pay",
        "post",
        "preview",
        "print",
        "receive",
        "record",
        "recover",
        "refund",
        "reopen",
        "reply",
        "require",
        "restore",
        "retain",
        "retry",
        "return",
        "rotate",
        "save",
        "schedule",
        "send",
        "ship",
        "show",
        "sign",
        "store",
        "substitute",
        "support",
        "sync",
        "take",
        "update",
        "use",
        "wait",
        "write",
        "reactivate",
        "reinstate",
        "remelt",
        "reprint",
        "register",
        "provide",
        "remove",
        "stop",
        "copy",
        "renew",
        "review",
        "grant",
        "reject",
        "follow",
        "list",
        "note",
    }
)
_IRREGULAR_VERB = {
    "kept": "keep",
    "paid": "pay",
    "sent": "send",
    "made": "make",
    "left": "leave",
    "lost": "lose",
    "shown": "show",
    "written": "write",
    "held": "hold",
    "gone": "go",
    "went": "go",
    "goes": "go",
    "does": "do",
    "did": "do",
    "done": "do",
    "has": "have",
    "had": "have",
    "is": "be",
    "are": "be",
    "was": "be",
    "were": "be",
    "been": "be",
}
_VERBISH = frozenset(
    {
        "be",
        "is",
        "are",
        "was",
        "were",
        "do",
        "does",
        "did",
        "have",
        "has",
        "had",
        "can",
        "could",
        "will",
        "would",
        "should",
        "may",
        "might",
        "must",
        "keep",
        "kept",
        "pay",
        "paid",
        "send",
        "sent",
        "make",
        "made",
        "get",
        "got",
        "go",
        "goes",
        "come",
        "take",
        "takes",
        "cost",
        "costs",
        "include",
        "includes",
        "require",
        "requires",
        "support",
        "supports",
        "allow",
        "allows",
        "lock",
        "locks",
        "store",
        "stores",
        "retain",
        "finish",
        "reply",
        "last",
        "lasts",
        "receive",
        "expire",
        "sync",
        "fail",
        "return",
        "limit",
        "disable",
        "issue",
        "rotate",
        "happen",
        "answer",
        "export",
        "download",
        "refund",
        "discard",
        "restore",
        "recover",
        "log",
        "sign",
        "stop",
        "stops",
        "call",
        "choose",
        "bill",
        "connect",
        "delete",
        "open",
        "wait",
        "confirm",
        "check",
        "add",
        "use",
        "need",
        "work",
        "mean",
        "means",
        "ship",
        "ships",
        "arrive",
        "apply",
        "appear",
        "appears",
        "qualify",
        "register",
        "provide",
        "cover",
        "covers",
        "syncs",
    }
)


class GeneratorUnavailableError(Exception):
    """A synthesis backend is not installed or cannot run here."""


@runtime_checkable
class Generator(Protocol):
    name: str

    def generate(self, docs: list[Doc], seeds: list[str], n: int, *, seed: int) -> list[Case]: ...


@runtime_checkable
class QuestionSynth(Protocol):
    name: str
    model: str
    cost_usd: float

    def synthesize(self, docs: list[Doc], n: int, rng: random.Random) -> list[Case]: ...


def run_sync[T](factory: Callable[[], Coroutine[Any, Any, T]]) -> T:
    """Run ``factory`` to completion, even when an event loop is already running."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(factory())

    result: list[T] = []
    error: list[BaseException] = []

    def _worker() -> None:
        try:
            result.append(asyncio.run(factory()))
        except Exception as exc:
            error.append(exc)

    thread = threading.Thread(target=_worker, daemon=True)
    thread.start()
    thread.join()
    if error:
        raise error[0]
    return result[0]


def slugify(text: str, limit: int = 48) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    if len(slug) > limit:
        slug = slug[:limit].rstrip("-")
    return slug or "case"


def assign_ids(cases: list[Case]) -> list[Case]:
    used: set[str] = set()
    out: list[Case] = []
    for case in cases:
        base = case.id or "case"
        if len(base) > 48:
            base = base[:48].rstrip("-") or "case"
        candidate = base
        if candidate in used:
            number = 2
            while True:
                suffix = f"-{number}"
                trimmed = base[: max(1, 48 - len(suffix))].rstrip("-") or "case"
                candidate = f"{trimmed}{suffix}"
                if candidate not in used:
                    break
                number += 1
        used.add(candidate)
        out.append(case if candidate == case.id else case.model_copy(update={"id": candidate}))
    return out


def _leading_word(question: str) -> str:
    match = re.match(r"[A-Za-z]+", question.strip())
    return match.group(0).lower() if match else ""


def _proper_nouns(texts: Sequence[str]) -> set[str]:
    """Capitalised mid-sentence tokens, plan names, acronyms, and code spans."""
    found: set[str] = set()
    for text in texts:
        for match in re.finditer(r"\b([A-Z][A-Za-z0-9]+)\s+plan\b", text):
            found.add(match.group(1).lower())
        for match in re.finditer(r"\b[A-Z]{2,}\b", text):
            found.add(match.group(0).lower())
        for match in re.finditer(r"`([^`]+)`", text):
            found.add(match.group(1).lower())
        for line in text.splitlines():
            body = re.sub(r"^#+\s*", "", line.strip())
            parts = body.split()
            for index, word in enumerate(parts):
                if index == 0:
                    continue
                raw = word.strip(".,;:()[]\"'`")
                if not raw or not raw[0].isupper() or raw.lower() in STOPWORDS:
                    continue
                if raw.isalpha() or raw.isupper():
                    found.add(raw.lower())
    return found


def _is_proper_surface(token: str, proper: set[str] | None = None) -> bool:
    raw = token.strip("`.,;:()[]\"'")
    if not raw:
        return False
    if proper and raw.lower() in proper:
        return True
    if raw.isupper() and len(raw) > 1 and raw.isalpha():
        return True
    if raw[:1].isupper() and raw.lower() not in STOPWORDS and not raw[:1].islower():
        return True
    return bool(_CODE_RE.fullmatch(raw))


def _is_acronym(token: str) -> bool:
    raw = token.strip("`.,;:")
    return bool(raw.isupper() and len(raw) > 1 and raw.isalpha())


def _is_function(token: str) -> bool:
    low = token.lower().strip(".,;:")
    return low in STOPWORDS or low in _EXTRA_FUNCTION or bool(re.fullmatch(r"\d+(?:\.\d+)?", low))


def _is_verbish(token: str) -> bool:
    low = token.lower().strip(".,;:")
    if low in _VERBISH or low in _VERB_BASES:
        return True
    return len(low) > 4 and (low.endswith("ing") or low.endswith("ed"))


def _squash(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip().rstrip(".")).strip()


def _np(text: str, proper: set[str]) -> str:
    text = _squash(text)
    text = re.sub(r"^(The|A|An)\b", lambda match: match.group(0).lower(), text, count=1)
    parts = text.split(" ")
    if not parts or not parts[0]:
        return text
    raw = parts[0].strip(".,;:")
    internal_cap = any(char.isupper() for char in raw[1:])
    acronym = raw.isupper() and len(raw) > 1 and raw.isalpha()
    if raw.lower() not in proper and not acronym and not internal_cap:
        parts[0] = raw[:1].lower() + raw[1:]
    return " ".join(parts)


def _head_np(text: str) -> str:
    text = re.split(
        r"\s+\b(?:per|on|in|for|at|to|during|with|from|before|after|once|when|and|across|into|over)\b",
        _squash(text),
        maxsplit=1,
        flags=re.I,
    )[0]
    return text.strip(" .;,")


def _plural_helper(subject: str) -> str:
    parts = subject.split()
    head = re.sub(r"[^A-Za-z-]", "", parts[-1] if parts else "")
    if head.lower() in {"data", "people", "staff"}:
        return "do"
    if head.lower().endswith("s") and not head.lower().endswith("ss"):
        return "do"
    return "does"


def _base_verb(word: str) -> str:
    low = word.lower()
    mapped = _IRREGULAR_VERB.get(low)
    if mapped:
        return mapped
    if low.endswith("ied") and len(low) > 4:
        return low[:-3] + "y"
    if low.endswith("ies") and len(low) > 4:
        return low[:-3] + "y"
    if low.endswith(("ches", "shes", "sses", "xes", "zes")) and len(low) > 4:
        return low[:-2]
    if low.endswith("s") and not low.endswith("ss") and len(low) > 3:
        return low[:-1]
    if low.endswith("ed") and len(low) > 4:
        stem = low[:-2]
        if stem + "e" in _VERB_BASES:
            return stem + "e"
        if len(stem) >= 2 and stem[-1] == stem[-2] and stem[-1] not in "aeiou":
            return stem[:-1]
        return stem
    return low


def _singular(word: str) -> str:
    low = word.lower()
    if low.endswith("ses") and len(low) > 4:
        return low[:-2]
    if low.endswith("s") and not low.endswith("ss") and len(low) > 3:
        return low[:-1]
    return low


def _ask(text: str) -> str:
    text = " ".join(text.split()).strip()
    if text.endswith("?"):
        text = text[:-1].rstrip()
    if text and text[0].islower():
        text = text[0].upper() + text[1:]
    return f"{text}?"


def _short(text: str, limit: int = 12) -> bool:
    words = text.split()
    return 1 <= len(words) <= limit and bool(re.search(r"[A-Za-z]", text))


def _mask_code(question: str) -> str:
    return _CODE_RE.sub(" CODE ", question)


def _run_allowed(run: list[str], reference: str | None) -> bool:
    if all(_is_proper_surface(token) for token in run):
        return True
    span = " ".join(token.lower().strip("`.,;:") for token in run)
    if reference:
        ref = re.sub(r"[^a-z0-9]+", " ", reference.lower())
        if span in ref:
            return True
    return False


def _salad(question: str, reference: str | None) -> bool:
    """True when the question jams 3+ content words that are not a real phrase."""
    masked = _mask_code(question)
    tokens = re.findall(r"[A-Za-z0-9][A-Za-z0-9'+./-]*", masked)
    run: list[str] = []

    def flush() -> bool:
        if len(run) >= 3 and not _run_allowed(run, reference):
            return True
        run.clear()
        return False

    for index, token in enumerate(tokens):
        raw = token.strip("`.,;:")
        proper_break = index > 0 and bool(raw) and raw[0].isupper() and raw.lower() not in STOPWORDS
        if token == "CODE" or _is_function(token) or _is_verbish(token) or _is_acronym(token) or proper_break:
            if flush():
                return True
            continue
        run.append(token)
    return flush()


def _answer_copied(question: str, reference: str) -> bool:
    q = re.sub(r"[^a-z0-9]+", " ", question.lower()).strip()
    ref = re.sub(r"[^a-z0-9]+", " ", reference.lower()).strip()
    if not ref:
        return False
    if ref in q:
        return True
    ref_words = ref.split()
    for size in range(min(len(ref_words), 8), 5, -1):
        for index in range(len(ref_words) - size + 1):
            if " ".join(ref_words[index : index + size]) in q:
                return True
    return False


def grammar_ok(question: str, reference: str | None = None) -> bool:
    """Reject ungrammatical, deictic, or answer-copying offline questions."""
    question = " ".join(question.split())
    if not question.endswith("?") or len(question.split()) < 4:
        return False
    if _leading_word(question) in _AMBIGUOUS:
        return False
    if _BAD_OPEN.search(question) or _DEICTIC_Q.search(question):
        return False
    lowered = question.lower()
    if lowered.startswith("if ") or " if the " in f" {lowered} ":
        return False
    if _DOES_AGREE.search(question):
        return False
    return not _salad(question, reference) and not (reference and _answer_copied(question, reference))


def _acceptable(question: str, reference: str) -> bool:
    question = " ".join(question.split())
    if not grammar_ok(question, reference):
        return False
    if question.rstrip("?").strip().lower() == reference.strip().rstrip(".").lower():
        return False
    ref_tokens = set(content_tokens(reference))
    if len(ref_tokens) < 3:
        return False
    shared = ref_tokens & set(content_tokens(question))
    if len(shared) / len(ref_tokens) > 0.9:
        return False
    need = 2 if len(ref_tokens) >= 4 else 1
    return len(shared) >= need


def _q_can_be_within(sentence: str, proper: set[str]) -> str | None:
    match = re.match(rf"^(?P<x>.+?) can be (?P<y>.+?) within (?:{_DUR})\b", sentence, re.I)
    if not match:
        return None
    action = match.group("y").strip()
    subject = _np(match.group("x"), proper)
    if not _short(subject, 12) or not _short(action, 6):
        return None
    return _ask(f"Within what time can {subject} be {action}")


def _q_must_be_within(sentence: str, proper: set[str]) -> str | None:
    match = re.match(rf"^(?P<subj>.+?) must be (?P<part>[A-Za-z]+) within (?:{_DUR})\b", sentence, re.I)
    if not match:
        return None
    subject = _np(match.group("subj"), proper)
    if not _short(subject, 10):
        return None
    return _ask(f"Within what time must {subject} be {match.group('part').lower()}")


def _q_must_be_by(sentence: str, proper: set[str]) -> str | None:
    match = re.match(
        r"^(?P<subj>.+?) must be (?P<part>[A-Za-z]+) by (?P<agent>.+?)(?: before| after|,|$)",
        sentence,
        re.I,
    )
    if not match:
        return None
    subject = _np(match.group("subj"), proper)
    if not _short(subject, 8):
        return None
    return _ask(f"Who must {_base_verb(match.group('part'))} {subject}")


def _q_finish_within(sentence: str, proper: set[str]) -> str | None:
    match = re.match(rf"^(?P<subj>.+?) (?P<verb>finishes|completes) within (?:{_DUR})\b", sentence, re.I)
    if not match:
        return None
    subject = _np(match.group("subj"), proper)
    if not _short(subject, 8):
        return None
    return _ask(f"How long does {subject} take to {_base_verb(match.group('verb'))}")


def _q_replies(sentence: str, proper: set[str]) -> str | None:
    match = re.match(rf"^(?P<subj>.+?) replies(?: by [A-Za-z]+)? within (?:{_DUR})\b", sentence, re.I)
    if not match:
        return None
    subject = _np(match.group("subj"), proper)
    if not _short(subject, 8):
        return None
    return _ask(f"How quickly does {subject} reply")


def _q_answers(sentence: str, proper: set[str]) -> str | None:
    match = re.match(rf"^(?P<subj>.+?) answers within (?:{_DUR})\b", sentence, re.I)
    if not match:
        return None
    subject = _np(match.group("subj"), proper)
    if not _short(subject, 10):
        return None
    return _ask(f"How quickly does {subject} answer")


def _q_arrive(sentence: str, proper: set[str]) -> str | None:
    match = re.match(rf"^(?P<subj>.+?) arrive within (?:{_DUR})\b", sentence, re.I)
    if not match:
        return None
    subject = _np(match.group("subj"), proper)
    if not _short(subject, 8):
        return None
    return _ask(f"How quickly do {subject} arrive")


def _q_receive_within(sentence: str, proper: set[str]) -> str | None:
    match = re.match(rf"^(?P<subj>.+?) receive (?P<obj>.+?) within (?:{_DUR})\b", sentence, re.I)
    if not match:
        return None
    subject = _np(match.group("subj"), proper)
    obj = _head_np(match.group("obj"))
    if not _short(subject, 8) or not _short(obj, 6):
        return None
    return _ask(f"How quickly do {subject} receive {obj}")


def _q_go_back(sentence: str, proper: set[str]) -> str | None:
    match = re.match(rf"^(?P<subj>.+?) go back (?P<mid>to .+?) within (?:{_DUR})\b", sentence, re.I)
    if not match:
        return None
    subject = _np(match.group("subj"), proper)
    mid = match.group("mid").strip()
    if not _short(subject, 8) or not _short(mid, 8):
        return None
    return _ask(f"How quickly do {subject} go back {mid}")


def _q_ship(sentence: str, proper: set[str]) -> str | None:
    match = re.match(rf"^(?P<subj>.+?) ships? within (?:{_DUR})\b", sentence, re.I)
    if not match:
        return None
    subject = _np(match.group("subj"), proper)
    if not _short(subject, 8):
        return None
    return _ask(f"How quickly {_plural_helper(subject)} {subject} ship")


def _q_passive_within(sentence: str, proper: set[str]) -> str | None:
    match = re.match(rf"^(?P<subj>.+?) are (?P<part>[A-Za-z]+ed) within (?:{_DUR})\b", sentence, re.I)
    if not match:
        return None
    subject = _np(match.group("subj"), proper)
    if not _short(subject, 8):
        return None
    return _ask(f"How quickly are {subject} {match.group('part').lower()}")


def _q_can_within(sentence: str, proper: set[str]) -> str | None:
    match = re.match(rf"^(?P<subj>.+?) can (?P<vp>.+?) within (?:{_DUR})\b", sentence, re.I)
    if not match or re.search(r"\bbe\b", match.group("vp"), re.I):
        return None
    subject = _np(match.group("subj"), proper)
    verb_phrase = match.group("vp").strip()
    if not _short(subject, 10) or not _short(verb_phrase, 12):
        return None
    return _ask(f"Within what time can {subject} {verb_phrase}")


def _q_passive_for(sentence: str, proper: set[str]) -> str | None:
    match = re.match(
        rf"^(?P<subj>.+?) (?P<be>is|are) (?P<part>kept|held|stored|retained|[A-Za-z]+ed) for (?:{_DUR})(?P<tail>.*)$",
        sentence,
        re.I,
    )
    if not match:
        return None
    subject = _np(match.group("subj"), proper)
    if not _short(subject, 10):
        return None
    extra = ""
    plan = re.match(r"\s+on the (\w+ plan)\b", match.group("tail"), re.I)
    if plan:
        extra = f" on the {plan.group(1)}"
    return _ask(f"How long {match.group('be').lower()} {subject} {match.group('part').lower()}{extra}")


def _q_keeps_for(sentence: str, proper: set[str]) -> str | None:
    match = re.match(
        rf"^(?P<subj>.+?) (?P<verb>keeps?|stores?) (?P<obj>.+?) for (?:{_DUR})\b",
        sentence,
        re.I,
    )
    if not match:
        return None
    subject = _np(match.group("subj"), proper)
    obj = re.sub(r"\s+(?:recoverable|available)$", "", _head_np(match.group("obj")), flags=re.I)
    if not _short(subject, 8) or not _short(obj, 6):
        return None
    return _ask(f"How long {_plural_helper(subject)} {subject} {_base_verb(match.group('verb'))} {obj}")


def _q_every(sentence: str, proper: set[str]) -> str | None:
    match = re.match(
        rf"^(?P<subj>.+?) (?P<mod>should|must) be (?P<part>[A-Za-z]+) every (?:{_DUR})\b",
        sentence,
        re.I,
    )
    if not match:
        return None
    subject = _np(match.group("subj"), proper)
    if not _short(subject, 8):
        return None
    return _ask(f"How often {match.group('mod').lower()} {subject} be {match.group('part').lower()}")


def _q_sync_every(sentence: str, proper: set[str]) -> str | None:
    match = re.match(rf"^(?P<subj>.+?) (?P<verb>syncs?) every (?:{_DUR})\b", sentence, re.I)
    if not match:
        return None
    subject = _np(match.group("subj"), proper)
    if not _short(subject, 6):
        return None
    return _ask(f"How often {_plural_helper(subject)} {subject} {_base_verb(match.group('verb'))}")


def _q_time_out(sentence: str, proper: set[str]) -> str | None:
    match = re.match(rf"^(?P<subj>.+?) time out after (?:{_DUR})\b", sentence, re.I)
    if not match:
        return None
    subject = _np(match.group("subj"), proper)
    if not _short(subject, 8):
        return None
    return _ask(f"After how long {_plural_helper(subject)} {subject} time out")


def _q_expires(sentence: str, proper: set[str]) -> str | None:
    match = re.match(rf"^(?P<subj>.+?) expires after (?:{_DUR})\b", sentence, re.I)
    if not match:
        return None
    subject = _np(match.group("subj"), proper)
    if not _short(subject, 10):
        return None
    return _ask(f"After how long does {subject} expire")


def _q_older_than(sentence: str, proper: set[str]) -> str | None:
    match = re.match(
        rf"^(?P<subj>.+?) is rejected when it is older than (?:{_DUR})\b",
        sentence,
        re.I,
    )
    if not match:
        return None
    subject = _np(match.group("subj"), proper)
    if not _short(subject, 8):
        return None
    return _ask(f"After how long is {subject} rejected")


def _q_lasts(sentence: str, proper: set[str]) -> str | None:
    match = re.match(rf"^(?P<subj>.+?) lasts (?:{_DUR})\b", sentence, re.I)
    if not match:
        return None
    subject = _np(match.group("subj"), proper)
    if not _short(subject, 8):
        return None
    return _ask(f"How long does {subject} last")


def _q_will_receive(sentence: str, proper: set[str]) -> str | None:
    match = re.match(
        r"^(?P<subj>.+?) will receive \d+ (?P<noun>.+?)(?: when (?P<when>.+))?$",
        sentence,
        re.I,
    )
    if not match:
        return None
    subject = _np(match.group("subj"), proper)
    noun = _head_np(match.group("noun"))
    if not _short(subject, 8) or not _short(noun, 6):
        return None
    helper = _plural_helper(subject)
    when = match.group("when")
    if when and _short(when, 8):
        return _ask(f"How many {noun} {helper} {subject} receive when {when}")
    return _ask(f"How many {noun} {helper} {subject} receive")


def _q_lock_after(sentence: str, proper: set[str]) -> str | None:
    match = re.match(
        r"^(?P<subj>.+?) locks? (?:the |a |an )?(?P<obj>[A-Za-z]+) after \d+\b",
        sentence,
        re.I,
    )
    if not match:
        return None
    subject = _np(match.group("subj"), proper)
    if not _short(subject, 6):
        return None
    return _ask(f"How many {subject} lock a {match.group('obj').lower()}")


def _q_times(sentence: str, proper: set[str]) -> str | None:
    match = re.match(
        r"^(?P<subj>.+?) (?P<be>are|is) (?P<part>[A-Za-z]+ed) \d+ times\b",
        sentence,
        re.I,
    )
    if not match:
        return None
    subject = _np(match.group("subj"), proper)
    if not _short(subject, 8):
        return None
    return _ask(f"How many times {match.group('be').lower()} {subject} {match.group('part').lower()}")


def _q_disabled_after(sentence: str, proper: set[str]) -> str | None:
    del proper
    match = re.match(
        r"^(?P<noun>[A-Za-z]+) that [A-Za-z]+ for \d+ consecutive "
        r"(?P<unit>day|hour|minute)s are (?P<part>[A-Za-z]+ed)\b",
        sentence,
        re.I,
    )
    if not match:
        return None
    noun = _singular(match.group("noun"))
    article = "an" if noun[:1].lower() in "aeiou" else "a"
    return _ask(
        f"After how many {match.group('unit').lower()}s is {article} {noun} {match.group('part').lower()}"
    )


def _q_rate(sentence: str, proper: set[str]) -> str | None:
    match = re.match(
        r"^(?P<subj>.+?) are limited to (?:a|an) (?P<kind>[A-Za-z]+) rate of \d+\b",
        sentence,
        re.I,
    )
    if not match:
        return None
    subject = re.sub(r"\s+who\b.*$", "", match.group("subj"), flags=re.I)
    subject = _np(subject, proper)
    if not _short(subject, 10):
        return None
    return _ask(f"What {match.group('kind').lower()} rate are {subject} limited to")


def _q_cost(sentence: str, proper: set[str]) -> str | None:
    plan = re.search(
        r"\bthe (?P<plan>[A-Z][\w]+) plan\b.{0,90}?\bcost of \$[\d.]+ per month",
        sentence,
    )
    if plan and re.search(r"\bpay\b", sentence, re.I):
        return _ask(f"How much does the {plan.group('plan')} plan cost per month")
    match = re.match(r"^(?P<subj>.+?) costs? \$[\d.]+", sentence, re.I)
    if not match:
        return None
    subject = _np(match.group("subj"), proper)
    if not _short(subject, 8):
        return None
    return _ask(f"How much {_plural_helper(subject)} {subject} cost")


def _q_price_is(sentence: str, proper: set[str]) -> str | None:
    match = re.match(r"^(?:The )?(?P<subj>.+?\bprice) is \$[\d.]+", sentence, re.I)
    if not match:
        return None
    subject = _np(match.group("subj"), proper)
    if not _short(subject, 8):
        return None
    return _ask(f"What is the {subject}")


def _q_includes(sentence: str, proper: set[str]) -> str | None:
    match = re.match(r"^(?P<subj>.+?) includes \d[\d,]* (?P<noun>.+)$", sentence, re.I)
    if not match:
        return None
    noun = re.sub(r"\s+free$", "", _head_np(match.group("noun")), flags=re.I)
    subject = _np(match.group("subj"), proper)
    if not _short(subject, 8) or not _short(noun, 6):
        return None
    return _ask(f"How many {noun} {_plural_helper(subject)} {subject} include")


def _q_allows(sentence: str, proper: set[str]) -> str | None:
    match = re.match(
        r"^(?P<subj>.+?) allows (?:up to|a maximum of) \d[\d,]* (?P<noun>.+)$",
        sentence,
        re.I,
    )
    if not match:
        return None
    noun = _head_np(match.group("noun"))
    subject = _np(match.group("subj"), proper)
    if not _short(subject, 10) or not _short(noun, 6):
        return None
    return _ask(f"How many {noun} {_plural_helper(subject)} {subject} allow")


def _q_can_up_to(sentence: str, proper: set[str]) -> str | None:
    match = re.match(r"^(?P<subj>.+?) can (?P<verb>[A-Za-z]+) up to \d+ (?P<noun>.+)$", sentence, re.I)
    if not match:
        return None
    noun = _head_np(match.group("noun"))
    subject = _np(match.group("subj"), proper)
    if not _short(subject, 8) or not _short(noun, 6):
        return None
    return _ask(f"How many {noun} can {subject} {match.group('verb').lower()}")


def _q_which_list(sentence: str, proper: set[str]) -> str | None:
    match = re.match(
        r"^(?P<subj>.+?) can (?P<vp>.+?) for the (?P<noun>[A-Za-z]+) (?P<list>[A-Z].+ and [A-Z].+)$",
        sentence,
    )
    if not match or "," not in match.group("list"):
        return None
    subject = _np(match.group("subj"), proper)
    verb_phrase = match.group("vp").strip()
    if not _short(subject, 6) or not _short(verb_phrase, 6):
        return None
    return _ask(f"Which {match.group('noun').lower()} can {subject} {verb_phrase} for")


def _q_not_by(sentence: str, proper: set[str]) -> str | None:
    match = re.match(r"^(?P<obj>.+?) are not (?P<part>[A-Za-z]+) by (?P<agent>[^;,]+)", sentence, re.I)
    if not match:
        return None
    agent = _np(match.group("agent"), proper)
    obj = _np(match.group("obj"), proper)
    if not _short(agent, 4) or not _short(obj, 6):
        return None
    helper = "Do" if _plural_helper(agent) == "do" else "Does"
    return _ask(f"{helper} {agent} {_base_verb(match.group('part'))} {obj}")


def _q_not_included(sentence: str, proper: set[str]) -> str | None:
    match = re.match(r"^(?P<obj>.+?) are not included on (?P<plan>the \w+ plan)\b", sentence, re.I)
    if not match:
        return None
    obj = _np(match.group("obj"), proper)
    if not _short(obj, 6):
        return None
    return _ask(f"Does {match.group('plan')} include {obj}")


def _q_pay_by(sentence: str, proper: set[str]) -> str | None:
    match = re.match(r"^(?P<subj>.+?) pay by [A-Za-z]+\b", sentence, re.I)
    if not match:
        return None
    subject = _np(match.group("subj"), proper)
    if not _short(subject, 6):
        return None
    return _ask(f"How do {subject} pay")


def _q_accepted(sentence: str, proper: set[str]) -> str | None:
    match = re.match(
        r"^(?P<method>.+?) are accepted for (?P<obj>.+?)(?: above\b| and\b|,|$)",
        sentence,
        re.I,
    )
    if not match:
        return None
    head = ""
    for word in re.findall(r"[A-Za-z]+", match.group("obj")):
        if word.lower() not in STOPWORDS and word.lower().endswith("s"):
            head = word.lower()
    method = _np(match.group("method"), proper)
    parts = method.split()
    if parts:
        parts[-1] = _singular(parts[-1])
    singular_method = " ".join(parts)
    if head and _short(singular_method, 4):
        return _ask(f"Which {head} can be paid by {singular_method}")
    if _short(method, 4):
        return _ask(f"When are {method} accepted")
    return None


def _q_supported(sentence: str, proper: set[str]) -> str | None:
    del proper
    match = re.search(r"\bare the supported (?P<noun>.+?)$", sentence, re.I)
    if not match:
        return None
    noun = match.group("noun").strip(" .")
    if not _short(noun, 4):
        return None
    return _ask(f"Which {noun} is supported")


def _q_plan_only(sentence: str, proper: set[str]) -> str | None:
    match = re.match(r"^(?P<feature>.+?) is included on the \w+ plan only\b", sentence, re.I)
    if not match:
        return None
    feature = _np(match.group("feature"), proper)
    if not _short(feature, 6):
        return None
    return _ask(f"Which plan includes {feature}")


def _q_available_plan(sentence: str, proper: set[str]) -> str | None:
    match = re.match(r"^(?P<feature>.+?) (?P<be>is|are) available on the \w+ plan\b", sentence, re.I)
    if not match:
        return None
    feature = _np(match.group("feature"), proper)
    if not _short(feature, 8):
        return None
    return _ask(f"On which plan {match.group('be').lower()} {feature} available")


def _q_on_day(sentence: str, proper: set[str]) -> str | None:
    match = re.match(r"^(?P<subj>.+?) (?P<be>is|are) (?P<part>[A-Za-z]+ed) on day \d+\b", sentence, re.I)
    if not match:
        return None
    subject = _np(match.group("subj"), proper)
    if not _short(subject, 8):
        return None
    return _ask(f"When {match.group('be').lower()} {subject} {match.group('part').lower()}")


def _q_takes(sentence: str, proper: set[str]) -> str | None:
    match = re.match(rf"^(?P<x>.+?) (?P<verb>takes?) (?:{_DUR})\b", sentence, re.I)
    if not match:
        return None
    subject = _np(match.group("x"), proper)
    if not _short(subject, 8):
        return None
    helper = "do" if match.group("verb").lower() == "take" else "does"
    return _ask(f"How long {helper} {subject} take")


def _q_takes_effect(sentence: str, proper: set[str]) -> str | None:
    match = re.match(r"^(?P<subj>.+?) takes effect\b", sentence, re.I)
    if not match:
        return None
    subject = _np(match.group("subj"), proper)
    if not _short(subject, 8):
        return None
    return _ask(f"When does {subject} take effect")


def _q_apply_on(sentence: str, proper: set[str]) -> str | None:
    match = re.match(r"^(?P<subj>.+?) apply on the\b", sentence, re.I)
    if not match:
        return None
    subject = _np(match.group("subj"), proper)
    if not _short(subject, 6):
        return None
    return _ask(f"When do {subject} apply")


def _q_grace(sentence: str, proper: set[str]) -> str | None:
    del proper
    if not re.search(rf"\bgrace period of (?:{_DUR})\b", sentence, re.I):
        return None
    return _ask("How long is the grace period")


def _q_named_period(sentence: str, proper: set[str]) -> str | None:
    del proper
    match = re.search(r"\d+[ -]day (?P<name>[A-Za-z][\w-]*) period\b", sentence)
    if not match:
        return None
    return _ask(f"How long is the {match.group('name')} period")


def _q_have_days(sentence: str, proper: set[str]) -> str | None:
    match = re.match(rf"^(?P<subj>.+?) have (?:{_DUR}) to (?P<vp>.+)$", sentence, re.I)
    if not match:
        return None
    verb_phrase = re.split(r"\s+before\b", match.group("vp"), maxsplit=1, flags=re.I)[0].strip()
    subject = _np(match.group("subj"), proper)
    if not _short(subject, 6) or not _short(verb_phrase, 8):
        return None
    return _ask(f"How long do {subject} have to {verb_phrase}")


def _q_size(sentence: str, proper: set[str]) -> str | None:
    match = re.match(r"^(?P<subj>.+?) are limited to \d+ MB\b", sentence, re.I)
    if not match:
        return None
    subject = _np(match.group("subj"), proper)
    if not _short(subject, 6):
        return None
    return _ask(f"What is the maximum size of {subject}")


def _q_minimum(sentence: str, proper: set[str]) -> str | None:
    del proper
    match = re.match(r"^The (?P<thing>(?:minimum|maximum) .+?) is \d+\b", sentence, re.I)
    if not match:
        return None
    thing = match.group("thing").split(",")[0].strip()
    if not _short(thing, 6):
        return None
    return _ask(f"What is the {thing}")


def _q_is_value(sentence: str, proper: set[str]) -> str | None:
    del proper
    match = re.match(r"^The (?P<thing>.+?) is (?P<val>\S+)$", sentence)
    if not match:
        return None
    value = match.group("val")
    if not re.search(r"[\d@]", value) and "-" not in value:
        return None
    thing = match.group("thing")
    if not _short(thing, 8):
        return None
    return _ask(f"What is the {thing}")


def _q_definition(sentence: str, proper: set[str]) -> str | None:
    del proper
    match = re.match(r"^The (?P<thing>.+?) is the (?P<defn>.+)$", sentence, re.I)
    if not match:
        return None
    thing = match.group("thing")
    if not _short(thing, 5) or len(match.group("defn").split()) < 3:
        return None
    if re.search(r"\b(below|above|following)\b", match.group("defn"), re.I):
        return None
    return _ask(f"What is the {thing}")


def _q_means(sentence: str, proper: set[str]) -> str | None:
    match = re.match(r"^(?P<subj>.+?) means\b", sentence, re.I)
    if not match:
        return None
    subject = _np(match.group("subj"), proper)
    if not _short(subject, 6):
        return None
    return _ask(f"What does {subject} mean")


def _q_supports(sentence: str, proper: set[str]) -> str | None:
    match = re.match(r"^(?P<subj>.+?) supports (?P<obj>.+)$", sentence, re.I)
    if not match:
        return None
    obj = re.split(r"\s+\b(?:for|at|on|with|that|which)\b", match.group("obj"), maxsplit=1, flags=re.I)[0]
    obj = _np(obj.strip(" ."), proper)
    subject = _np(match.group("subj"), proper)
    if "," in obj or not _short(subject, 8) or not _short(obj, 6):
        return None
    helper = "Do" if _plural_helper(subject) == "do" else "Does"
    return _ask(f"{helper} {subject} support {obj}")


def _q_requires(sentence: str, proper: set[str]) -> str | None:
    match = re.match(r"^(?P<subj>.+?) requires (?P<obj>.+)$", sentence, re.I)
    if not match:
        return None
    obj = re.split(r"\s+before\b", match.group("obj"), maxsplit=1, flags=re.I)[0].strip()
    subject = _np(match.group("subj"), proper)
    if not _short(subject, 8):
        return None
    if re.match(r"version\b", obj, re.I):
        return _ask(f"Which version does {subject} require")
    if _short(obj, 8):
        return _ask(f"What does {subject} require")
    return None


def _q_must_verb(sentence: str, proper: set[str]) -> str | None:
    match = re.match(
        r"^(?P<subj>.+?) must (?P<verb>[A-Za-z]+) .+?(?: before| after| when)\b",
        sentence,
        re.I,
    )
    if not match or match.group("verb").lower() == "be":
        return None
    subject = _np(match.group("subj"), proper)
    if not _short(subject, 6):
        return None
    return _ask(f"What must {subject} {match.group('verb').lower()}")


def _q_do_not_qualify(sentence: str, proper: set[str]) -> str | None:
    match = re.match(r"^(?P<subj>.+?) do not qualify for (?P<obj>.+?)(?:,| but|$)", sentence, re.I)
    if not match:
        return None
    obj = match.group("obj").strip()
    subject = _np(match.group("subj"), proper)
    if not _short(subject, 6) or not _short(obj, 5):
        return None
    return _ask(f"Do {subject} qualify for {obj}")


def _q_name_list(sentence: str, proper: set[str]) -> str | None:
    match = re.match(
        r"^(?P<subj>.+?) are (?P<list>[A-Z][\w]+(?:, [A-Z][\w]+)*, and [A-Z][\w]+)$",
        sentence,
    )
    if not match:
        return None
    subject = _np(match.group("subj"), proper)
    if not _short(subject, 4):
        return None
    return _ask(f"What are the {subject}")


def _q_appears(sentence: str, proper: set[str]) -> str | None:
    if not re.search(r"\b(after|when|once)\b", sentence, re.I):
        return None
    match = re.match(r"^(?P<subj>.+?) appears\b", sentence, re.I)
    if not match:
        return None
    subject = _np(match.group("subj"), proper)
    if not _short(subject, 8):
        return None
    return _ask(f"When does {subject} appear")


def _q_immediately(sentence: str, proper: set[str]) -> str | None:
    match = re.match(r"^(?P<subj>.+?) are (?P<part>[A-Za-z]+ed) immediately\b", sentence, re.I)
    if not match:
        return None
    subject = _np(match.group("subj"), proper)
    if not _short(subject, 6):
        return None
    return _ask(f"When are {subject} {match.group('part').lower()}")


_BUILDERS: tuple[Callable[[str, set[str]], str | None], ...] = (
    _q_can_be_within,
    _q_must_be_within,
    _q_must_be_by,
    _q_finish_within,
    _q_replies,
    _q_answers,
    _q_arrive,
    _q_receive_within,
    _q_go_back,
    _q_ship,
    _q_passive_within,
    _q_can_within,
    _q_passive_for,
    _q_keeps_for,
    _q_every,
    _q_sync_every,
    _q_time_out,
    _q_expires,
    _q_older_than,
    _q_lasts,
    _q_will_receive,
    _q_lock_after,
    _q_times,
    _q_disabled_after,
    _q_rate,
    _q_cost,
    _q_price_is,
    _q_includes,
    _q_allows,
    _q_can_up_to,
    _q_which_list,
    _q_not_by,
    _q_not_included,
    _q_pay_by,
    _q_accepted,
    _q_supported,
    _q_plan_only,
    _q_available_plan,
    _q_on_day,
    _q_takes,
    _q_takes_effect,
    _q_apply_on,
    _q_grace,
    _q_named_period,
    _q_have_days,
    _q_size,
    _q_minimum,
    _q_is_value,
    _q_definition,
    _q_means,
    _q_supports,
    _q_requires,
    _q_must_verb,
    _q_do_not_qualify,
    _q_name_list,
    _q_appears,
    _q_immediately,
)


def _first_clause(sentence: str) -> str:
    return re.split(r";|\s+\band\b\s+", sentence, maxsplit=1, flags=re.I)[0].strip()


def _question_from(sentence: str, reference: str, proper: set[str]) -> str | None:
    """Return a grammatical question, or None when no template fits the sentence."""
    prepared = _squash(sentence)
    texts = [prepared]
    clause = _first_clause(prepared)
    if clause and clause != prepared:
        texts.append(clause)
    for text in texts:
        for builder in _BUILDERS:
            candidate = builder(text, proper)
            if candidate and _acceptable(candidate, reference):
                return candidate
    return None


def _usable(sentence: str) -> bool:
    count = len(sentence.split())
    if not 6 <= count <= 42 or _PRONOUN_START.match(sentence):
        return False
    if re.match(r"^if\b", sentence, re.I):
        return False
    if re.search(r"\b(below|the following|as follows)\b", sentence, re.I):
        return False
    return re.match(r"^when\b.+,\s*(?:open|wait|confirm|check|allow|add|collect)\b", sentence, re.I) is None


def _informative(sentence: str) -> bool:
    return bool(
        _NUMBER_RE.search(sentence)
        or _DURATION_RE.search(sentence)
        or _LIMIT_RE.search(sentence)
        or _MODAL_RE.search(sentence)
    )


def _reference_at(sents: list[str], index: int) -> str:
    reference = sents[index]
    if index + 1 < len(sents) and _PRONOUN_START.match(sents[index + 1]):
        reference = f"{reference} {sents[index + 1]}"
    return reference


def _case(question: str, reference: str | None, sources: list[str], origin: str) -> Case:
    text = question.strip()
    if text and not text.endswith("?"):
        text += "?"
    return Case(id=slugify(text), input=text, reference=reference, sources=sources, origin=origin)


class OfflineSynth:
    """Deterministic rule-based question writer. No network calls."""

    name = "offline"
    model = "offline"

    def __init__(self) -> None:
        self.cost_usd = 0.0

    def synthesize(self, docs: list[Doc], n: int, rng: random.Random) -> list[Case]:
        del rng
        self.cost_usd = 0.0
        if n <= 0:
            return []
        proper = _proper_nouns([doc.text for doc in docs])
        per_doc: list[list[tuple[str, str, Doc]]] = []
        for doc in docs:
            found = sentences(doc.text)
            ranked: list[tuple[int, int, str, str]] = []
            for index, sentence in enumerate(found):
                if not _usable(sentence):
                    continue
                priority = 0 if _informative(sentence) else 1
                ranked.append((priority, index, sentence, _reference_at(found, index)))
            ranked.sort(key=lambda item: (item[0], item[1]))
            per_doc.append([(sentence, reference, doc) for _, _, sentence, reference in ranked])

        seen: set[str] = set()
        cases: list[Case] = []
        while len(cases) < n and any(per_doc):
            progressed = False
            for bucket in per_doc:
                if len(cases) >= n or not bucket:
                    continue
                sentence, reference, doc = bucket.pop(0)
                progressed = True
                if sentence in seen:
                    continue
                question = _question_from(sentence, reference, proper)
                if question is None:
                    continue
                seen.add(sentence)
                cases.append(_case(question, reference, [doc.id], "generated"))
            if not progressed:
                break
        return assign_ids(cases)


# Words that every question shares; pairing on them would join unrelated facts.
_TOPIC_STOP = frozenset({"many", "much", "long", "often", "mean", "time", "plan", "includ", "allow"})


def _topic_terms(question: str) -> tuple[set[str], set[str]]:
    """(capitalised terms after the first word, other content stems) of a question."""
    tokens = re.findall(r"[A-Za-z][A-Za-z0-9-]*", question)
    caps = {t.lower() for t in tokens[1:] if t[0].isupper()}
    content = {t for t in content_tokens(question) if t not in _TOPIC_STOP and not t.isdigit()}
    return caps, content


def _join_questions(first: str, second: str) -> str:
    head = first.rstrip(" ?")
    tail = second.strip()
    if tail and not tail.split()[0].isupper():
        tail = tail[0].lower() + tail[1:]
    return f"{head}, and {tail}"


def compose_multihop(cases: Sequence[Case], k: int, rng: random.Random) -> list[Case]:
    """Join pairs of single-fact questions about the same topic from different chunks.

    The offline stand-in for Ragas multi-hop questions: answering needs both chunks, which is
    what exposes retrievers that return too few of them. Each input case is used at most once.
    """
    if k <= 0:
        return []
    singles = [c for c in cases if c.reference and len(c.sources) == 1]
    terms = {c.id: _topic_terms(c.input) for c in singles}
    pairs: list[tuple[int, str, str, Case, Case]] = []
    for i, a in enumerate(singles):
        for b in singles[i + 1 :]:
            if a.sources[0] == b.sources[0]:
                continue
            shared_caps = terms[a.id][0] & terms[b.id][0]
            shared = terms[a.id][1] & terms[b.id][1]
            if not shared_caps and not shared:
                continue
            if len(a.input.split()) + len(b.input.split()) > 28:
                continue
            pairs.append((0 if shared_caps else 1, a.id, b.id, a, b))
    pairs.sort(key=lambda p: (p[0], p[1], p[2]))
    strong = [p for p in pairs if p[0] == 0]
    weak = [p for p in pairs if p[0] == 1]
    rng.shuffle(strong)
    rng.shuffle(weak)
    used: set[str] = set()
    out: list[Case] = []
    for _, _, _, a, b in [*strong, *weak]:
        if len(out) >= k:
            break
        if a.id in used or b.id in used:
            continue
        question = _join_questions(a.input, b.input)
        reference = f"{(a.reference or '').strip()} {(b.reference or '').strip()}".strip()
        if not grammar_ok(question):
            continue
        used.update((a.id, b.id))
        out.append(_case(question, reference, [*a.sources, *b.sources], "generated_multihop"))
    return out


class LLMSynth:
    """One JSON completion per sampled chunk (or chunk pair, when multi-hop)."""

    name = "llm"

    def __init__(self, model: str, *, multi_hop: bool = False) -> None:
        self.model = model
        self.multi_hop = multi_hop
        self.cost_usd = 0.0

    def synthesize(self, docs: list[Doc], n: int, rng: random.Random) -> list[Case]:
        cases, cost = run_sync(lambda: self._synthesize(docs, n, rng))
        self.cost_usd = cost
        return cases

    async def _synthesize(self, docs: list[Doc], n: int, rng: random.Random) -> tuple[list[Case], float]:
        if n <= 0 or not docs:
            return [], 0.0
        cost = 0.0
        cases: list[Case] = []
        errors: list[str] = []
        if self.multi_hop:
            pairs = _sample_pairs(docs, n, rng)
            for left, right in pairs:
                try:
                    data, result = await complete_json(
                        self.model,
                        multihop_messages(
                            title_a=left.title,
                            source_a=left.id,
                            text_a=left.text,
                            title_b=right.title,
                            source_b=right.id,
                            text_b=right.text,
                        ),
                        max_tokens=500,
                    )
                except LLMError as exc:
                    errors.append(str(exc))
                    continue
                cost += result.cost_usd
                question = str(data.get("question") or "").strip()
                answer = str(data.get("answer") or "").strip()
                if question and answer:
                    cases.append(_case(question, answer, [left.id, right.id], "generated_multihop"))
        else:
            for doc in _sample_docs(docs, n, rng):
                try:
                    data, result = await complete_json(
                        self.model,
                        synth_messages(title=doc.title, source_id=doc.id, text=doc.text),
                        max_tokens=500,
                    )
                except LLMError as exc:
                    errors.append(str(exc))
                    continue
                cost += result.cost_usd
                question = str(data.get("question") or "").strip()
                answer = str(data.get("answer") or "").strip()
                if question and answer:
                    cases.append(_case(question, answer, [doc.id], "generated"))
        if not cases and errors:
            raise LLMError(errors[-1])
        return assign_ids(cases), cost


def _sample_docs(docs: list[Doc], n: int, rng: random.Random) -> list[Doc]:
    source = list(docs)
    picked: list[Doc] = []
    while len(picked) < n:
        rng.shuffle(source)
        need = n - len(picked)
        picked.extend(source[:need])
        if len(source) >= need:
            break
    return picked


def _sample_pairs(docs: list[Doc], n: int, rng: random.Random) -> list[tuple[Doc, Doc]]:
    grouped: dict[str, list[Doc]] = defaultdict(list)
    for doc in docs:
        grouped[doc.path].append(doc)
    pairs: list[tuple[Doc, Doc]] = []
    for path in sorted(grouped):
        items = list(grouped[path])
        rng.shuffle(items)
        if len(items) < 2:
            continue
        for index in range(len(items) - 1):
            pairs.append((items[index], items[index + 1]))
    rng.shuffle(pairs)
    return pairs[:n]


class RagasSynth:
    """Best-effort wrapper around ragas 0.2 TestsetGenerator.

    Raises ``GeneratorUnavailableError`` when ragas is not installed.
    """

    name = "ragas"

    def __init__(self, model: str = "default") -> None:
        self.model = model
        self.cost_usd = 0.0

    def synthesize(self, docs: list[Doc], n: int, rng: random.Random) -> list[Case]:
        del rng
        self.cost_usd = 0.0
        try:
            import ragas  # noqa: F401
        except ImportError as exc:
            raise GeneratorUnavailableError(
                "ragas is not installed: uv pip install 'evalcore[ragas]'"
            ) from exc
        return assign_ids(self._from_ragas(docs, n))

    def _from_ragas(self, docs: list[Doc], n: int) -> list[Case]:
        import importlib

        testset_mod = importlib.import_module("ragas.testset")
        generator_cls = testset_mod.TestsetGenerator
        documents = _langchain_documents(docs)
        generator: Any = _ragas_generator(generator_cls, self.model)
        testset: Any = generator.generate_with_langchain_docs(documents, testset_size=n)
        frame: Any = testset.to_pandas()
        records = frame.to_dict(orient="records")
        cases: list[Case] = []
        if not isinstance(records, list):
            return cases
        for row in records:
            if not isinstance(row, dict):
                continue
            question = str(row.get("user_input") or row.get("question") or "").strip()
            if not question:
                continue
            reference_raw = row.get("reference")
            reference = str(reference_raw).strip() if reference_raw else None
            contexts = _as_str_list(row.get("reference_contexts"))
            synthesizer = str(row.get("synthesizer_name") or "")
            origin = "generated_multihop" if "multi" in synthesizer.lower() else "generated"
            cases.append(_case(question, reference, _match_sources(contexts, docs), origin))
        return cases


def _as_str_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    if isinstance(value, list | tuple):
        return [str(item) for item in value if item]
    return [str(value)]


def _langchain_documents(docs: list[Doc]) -> list[Any]:
    import importlib

    try:
        module = importlib.import_module("langchain_core.documents")
    except ImportError:
        module = importlib.import_module("langchain.schema")
    document_cls = module.Document
    return [
        document_cls(page_content=doc.text, metadata={"id": doc.id, "source": doc.path, "title": doc.title})
        for doc in docs
    ]


def _ragas_generator(generator_cls: Any, model: str) -> Any:
    import importlib

    try:
        llm_mod = importlib.import_module("ragas.llms")
        embed_mod = importlib.import_module("ragas.embeddings")
        llm = llm_mod.llm_factory(model)
        embeddings = embed_mod.embedding_factory()
        return generator_cls(llm=llm, embedding_model=embeddings)
    except Exception:
        try:
            return generator_cls.from_langchain()
        except Exception:
            return generator_cls()


def _match_sources(contexts: list[str], docs: list[Doc]) -> list[str]:
    sources: list[str] = []
    for context in contexts:
        stripped = context.strip()
        matched = False
        for doc in docs:
            if stripped == doc.text.strip() or stripped in doc.text or doc.text in stripped:
                if doc.id not in sources:
                    sources.append(doc.id)
                matched = True
                break
        if not matched and stripped and stripped not in sources:
            sources.append(stripped[:80])
    return sources
