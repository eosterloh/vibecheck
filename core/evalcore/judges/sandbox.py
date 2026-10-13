"""Opt-in subprocess runner for OpenAI-style ``python`` graders."""

from __future__ import annotations

import json
import math
import resource
import subprocess
import sys
import tempfile
from collections.abc import Callable
from typing import Any

# Best-effort network block is installed before the user source is exec'd.
_WRAPPER = r"""
import json
import math
import socket
import sys

def _blocked(*_args, **_kwargs):
    raise PermissionError("network disabled in sandbox")

socket.socket = _blocked
socket.create_connection = _blocked

def _emit(payload):
    sys.stdout.write(json.dumps(payload) + "\n")
    sys.stdout.flush()

try:
    raw = sys.stdin.read()
    data = json.loads(raw) if raw.strip() else {}
    source = data.get("source") or ""
    sample = data.get("sample") if isinstance(data.get("sample"), dict) else {}
    item = data.get("item") if isinstance(data.get("item"), dict) else {}
    namespace = {"__name__": "__grader__"}
    exec(compile(source, "<grader>", "exec"), namespace)
    grade = namespace.get("grade")
    if not callable(grade):
        _emit({"error": "missing grade(sample, item)"})
    else:
        score = grade(sample, item)
        if isinstance(score, bool) or not isinstance(score, (int, float)):
            _emit({"error": "grade() returned non-numeric %s" % type(score).__name__})
        elif not math.isfinite(float(score)):
            _emit({"error": "grade() returned a non-finite score"})
        else:
            _emit({"score": float(score)})
except BaseException as exc:
    _emit({"error": "%s: %s" % (type(exc).__name__, exc)})
"""


class SandboxError(Exception):
    """A python grader timed out, crashed, or returned a non-numeric score."""


def run_python_grader(
    source: str,
    sample: dict[str, Any],
    item: dict[str, Any],
    *,
    timeout_s: float = 5.0,
    memory_mb: int = 512,
) -> float:
    """Run ``def grade(sample, item) -> float`` in a child interpreter and return its score.

    This is best-effort isolation for trusted-ish imported graders, not a security boundary.
    The child is a fresh process with a scrubbed environment, a CPU/address-space cap, and a
    monkeypatch that refuses new sockets. A hostile grader can still escape it.

    The returned float is not clipped.
    """
    try:
        payload = json.dumps({"source": source, "sample": sample, "item": item})
    except (TypeError, ValueError) as exc:
        raise SandboxError(f"grader input is not JSON-serializable: {exc}") from exc

    with tempfile.TemporaryDirectory(prefix="evalcore-grader-") as cwd:
        try:
            completed = subprocess.run(
                [sys.executable, "-I", "-c", _WRAPPER],
                input=payload,
                capture_output=True,
                text=True,
                encoding="utf-8",
                cwd=cwd,
                env={"PATH": "/usr/bin:/bin"},
                timeout=timeout_s,
                preexec_fn=_limits(memory_mb, timeout_s),
            )
        except subprocess.TimeoutExpired as exc:
            raise SandboxError(f"timed out after {timeout_s:g}s") from exc
        except OSError as exc:
            raise SandboxError(str(exc)) from exc
    return _parse_output(completed.stdout, completed.stderr, completed.returncode)


def _limits(memory_mb: int, timeout_s: float) -> Callable[[], None]:
    address_bytes = int(memory_mb) * 1024 * 1024
    cpu_seconds = math.ceil(timeout_s) + 1

    def _apply() -> None:
        resource.setrlimit(resource.RLIMIT_AS, (address_bytes, address_bytes))
        resource.setrlimit(resource.RLIMIT_CPU, (cpu_seconds, cpu_seconds))

    return _apply


def _parse_output(stdout: str, stderr: str, returncode: int) -> float:
    for line in reversed(stdout.splitlines()):
        text = line.strip()
        if not text.startswith("{"):
            continue
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            continue
        if not isinstance(data, dict):
            continue
        if "error" in data and "score" not in data:
            raise SandboxError(str(data["error"]))
        if "score" not in data:
            continue
        return _as_float(data["score"])
    detail = (stderr or stdout).strip()
    if not detail:
        detail = f"grader exited with status {returncode}"
    raise SandboxError(detail.splitlines()[-1])


def _as_float(score: object) -> float:
    if isinstance(score, bool) or not isinstance(score, (int, float)):
        raise SandboxError(f"grade() returned non-numeric {type(score).__name__}")
    value = float(score)
    if not math.isfinite(value):
        raise SandboxError("grade() returned a non-finite score")
    return value
