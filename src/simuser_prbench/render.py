"""Render a thread header as Markdown, for the instruction."""

from __future__ import annotations

from .models import Thread
from .timeutil import human


def thread_header(t: Thread) -> str:
    kind = "Pull request" if t.kind == "pull" else "Issue"
    labels = ", ".join(t.final_labels) or "none"
    state = t.final_state + (f" ({t.final_state_reason})" if t.final_state_reason else "")
    return (
        f"# {kind} {t.repo}#{t.number}: {t.title}\n\n"
        f"- Opened by @{t.author} on {human(t.created_at)}\n"
        f"- State: {state}\n"
        f"- Labels: {labels}\n"
    )
