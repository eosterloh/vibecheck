"""Environment-backed settings. Missing credentials raise NotConfigured; nothing here has a default secret."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


class NotConfigured(Exception):
    """A human step in SETUP.md has not been done yet."""


def _raw(name: str) -> str | None:
    value = os.environ.get(name)
    if value is None or not value.strip():
        return None
    return value.strip()


def _flag(name: str) -> bool:
    return (_raw(name) or "").lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    app_id: str | None
    private_key: str | None
    webhook_secret: str | None
    action_token: str | None
    state_dir: Path
    allow_private: bool
    inline_worker: bool

    @classmethod
    def from_env(cls) -> Settings:
        state = Path(_raw("EVALHOST_STATE_DIR") or ".evalhost")
        return cls(
            app_id=_raw("GITHUB_APP_ID"),
            private_key=_raw("GITHUB_APP_PRIVATE_KEY"),
            webhook_secret=_raw("GITHUB_WEBHOOK_SECRET"),
            action_token=_raw("EVALHOST_ACTION_TOKEN"),
            state_dir=state,
            allow_private=_flag("EVALHOST_ALLOW_PRIVATE"),
            inline_worker=(_raw("EVALHOST_WORKER") or "inline") == "inline",
        )

    def require_app(self) -> tuple[str, str]:
        if not self.app_id or not self.private_key:
            raise NotConfigured(
                "GitHub App credentials are not set. Add GITHUB_APP_ID and GITHUB_APP_PRIVATE_KEY "
                "(PEM). See SETUP.md."
            )
        return self.app_id, self.private_key.replace("\\n", "\n")

    def require_webhook_secret(self) -> str:
        if not self.webhook_secret:
            raise NotConfigured("GITHUB_WEBHOOK_SECRET is not set. See SETUP.md.")
        return self.webhook_secret

    def require_action_token(self) -> str:
        if not self.action_token:
            raise NotConfigured("EVALHOST_ACTION_TOKEN is not set. See SETUP.md.")
        return self.action_token
