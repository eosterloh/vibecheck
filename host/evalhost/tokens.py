"""Per-repo ingest tokens. SQLite stores the SHA-256 digest, never the plaintext."""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets

from .state import State

REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
PREFIX_RE = re.compile(r"^[0-9a-f]{8}$")


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def issue_ingest_token(state: State, repo: str) -> tuple[str, str]:
    """Return ``(plaintext, prefix)``. The plaintext is not written to ``state``."""
    if not REPO_RE.fullmatch(repo):
        raise ValueError("repo must be owner/name")
    raw = "ingest_" + secrets.token_urlsafe(32)
    prefix = secrets.token_hex(4)
    state.insert_ingest_token(repo, hash_token(raw), prefix)
    return raw, prefix


def repo_for_ingest_token(state: State, token: str) -> str | None:
    if not token or token.strip() != token or len(token) < 16:
        return None
    digest = hash_token(token)
    found = state.find_ingest_token(digest)
    if found is None:
        return None
    stored, repo = found
    if not hmac.compare_digest(stored, digest):
        return None
    return repo
