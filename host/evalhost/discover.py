"""Find the LLM HTTP endpoint by reading the repo. No network."""

from __future__ import annotations

import re
from dataclasses import dataclass

_ROUTE = re.compile(
    r"""@(?:app|api|router)\.(post|put)\(\s*['"]([^'"]+)['"]""",
    re.I,
)
_EXPRESS = re.compile(
    r"""\b(?:app|router)\.(post|put)\(\s*['"]([^'"]+)['"]""",
    re.I,
)
_SKIP_PREFIXES = ("node_modules/", ".git/", "vendor/", ".venv/")
_SKIP_PATHS = {"/health", "/healthz", "/ready", "/live", "/metrics"}


@dataclass(frozen=True)
class EndpointCandidate:
    method: str
    path: str
    file: str
    body_template: str
    reason: str


def _body_template(text: str) -> str:
    if re.search(r"\bquestion\b", text):
        return '{"question": "{{input}}"}'
    if re.search(r"\bmessages\b", text):
        return '{"messages": [{"role": "user", "content": "{{input}}"}]}'
    if re.search(r"\bprompt\b", text):
        return '{"prompt": "{{input}}"}'
    return '{"input": "{{input}}"}'


def discover(files: dict[str, str]) -> list[EndpointCandidate]:
    found: list[EndpointCandidate] = []
    for path, text in sorted(files.items()):
        if path.startswith(_SKIP_PREFIXES) or "/tests/" in f"/{path}" or path.startswith("tests/"):
            continue
        if not path.endswith((".py", ".ts", ".js", ".mjs")):
            continue
        for match in list(_ROUTE.finditer(text)) + list(_EXPRESS.finditer(text)):
            method, route = match.group(1).upper(), match.group(2)
            if route.rstrip("/") in _SKIP_PATHS:
                continue
            found.append(
                EndpointCandidate(
                    method=method,
                    path=route,
                    file=path,
                    body_template=_body_template(text),
                    reason=f"{method} {route} in {path}",
                )
            )
    # One entry per method+path. Prefer the shortest file path (app code over copies).
    unique: dict[tuple[str, str], EndpointCandidate] = {}
    for candidate in found:
        key = (candidate.method, candidate.path)
        current = unique.get(key)
        if current is None or len(candidate.file) < len(current.file):
            unique[key] = candidate
    return list(unique.values())


def doc_paths(files: dict[str, str]) -> list[str]:
    out = []
    for path in sorted(files):
        if path.startswith(_SKIP_PREFIXES):
            continue
        if (
            path.endswith((".md", ".mdx", ".txt", ".html", ".htm"))
            and "README" not in path.split("/")[-1].upper()
        ):
            out.append(path)
    return out
