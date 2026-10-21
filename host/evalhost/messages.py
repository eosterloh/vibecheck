"""The one comment a human sees when the agent cannot continue, plus the sticky scorecard marker."""

from __future__ import annotations

SCORECARD_MARKER = "<!-- evalbot-scorecard -->"
BLOCKED_MARKER = "<!-- evalbot-blocked -->"

ASK_ENDPOINT = (
    "Reply with the HTTP route to gate, on one line, for example: "
    '`POST /ask` with JSON `{"question": "..."}`.'
)
ASK_WHICH = "Reply with the one route to gate, for example: `POST /ask`."
ASK_URL = (
    "Reply with the preview URL of a running build, for example `https://my-app.vercel.app/ask`. "
    "Private endpoints can use Action mode instead (see docs/action-mode.md)."
)
ASK_DOCS = "Add a markdown docs folder, or reply with the path that holds the docs."
ASK_PROBE = "Reply with the JSON path of the answer field, for example `$.answer`."


def blocked_body(reason: str, ask: str) -> str:
    return (
        f"{BLOCKED_MARKER}\n"
        f"**Blocked on you.** {reason}\n\n"
        f"{ask}\n\n"
        "This is the only thing needed. Once you reply, the setup agent continues on its own.\n"
    )


def scorecard_body(markdown: str) -> str:
    return f"{SCORECARD_MARKER}\n{markdown}"
