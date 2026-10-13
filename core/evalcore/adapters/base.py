from __future__ import annotations

from types import TracebackType
from typing import Protocol, Self, runtime_checkable

from ..models import Case, Response


@runtime_checkable
class Adapter(Protocol):
    """Calls the system under test for one case. Never raises for target failures: returns Response(error=...)."""

    async def call(self, case: Case) -> Response: ...

    async def aclose(self) -> None: ...

    async def __aenter__(self) -> Self: ...

    async def __aexit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None
    ) -> None: ...

    def describe(self) -> str:
        """Human-readable target description for RunResult.target (no secrets)."""
        ...
