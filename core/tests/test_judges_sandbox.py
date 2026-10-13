from __future__ import annotations

import time

import pytest

from evalcore.judges.sandbox import SandboxError, run_python_grader


def test_grade_returns_score_and_sees_payload() -> None:
    source = (
        "def grade(sample, item):\n"
        "    if sample.get('output_text') != 'hello' or item.get('n') != 3:\n"
        "        raise AssertionError('payload not forwarded')\n"
        "    return 0.7\n"
    )
    assert run_python_grader(source, {"output_text": "hello"}, {"n": 3}) == 0.7


def test_score_is_not_clipped() -> None:
    source = "def grade(sample, item):\n    return 2.5\n"
    assert run_python_grader(source, {}, {}) == 2.5


def test_exception_is_sandbox_error() -> None:
    source = "def grade(sample, item):\n    raise RuntimeError('grader blew up')\n"
    with pytest.raises(SandboxError, match="grader blew up"):
        run_python_grader(source, {}, {})


def test_missing_grade_and_non_numeric() -> None:
    with pytest.raises(SandboxError, match="missing grade"):
        run_python_grader("x = 1\n", {}, {})
    source = "def grade(sample, item):\n    return 'nope'\n"
    with pytest.raises(SandboxError, match="non-numeric"):
        run_python_grader(source, {}, {})


def test_infinite_loop_times_out() -> None:
    source = "def grade(sample, item):\n    while True:\n        pass\n"
    started = time.perf_counter()
    with pytest.raises(SandboxError, match=r"timed out after 1s"):
        run_python_grader(source, {}, {}, timeout_s=1)
    assert time.perf_counter() - started < 5


def test_socket_connect_is_blocked() -> None:
    source = (
        "import socket\n"
        "def grade(sample, item):\n"
        "    sock = socket.socket()\n"
        "    sock.connect(('127.0.0.1', 1))\n"
        "    return 1.0\n"
    )
    with pytest.raises(SandboxError, match="network"):
        run_python_grader(source, {}, {})


def test_env_does_not_leak(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EVALCORE_SECRET", "hunter2")
    source = (
        "import os\ndef grade(sample, item):\n    return 1.0 if os.environ.get('EVALCORE_SECRET') else 0.0\n"
    )
    assert run_python_grader(source, {}, {}) == 0.0


def test_docstring_is_best_effort_not_a_boundary() -> None:
    doc = run_python_grader.__doc__ or ""
    assert "best-effort" in doc
    assert "not a security boundary" in doc
