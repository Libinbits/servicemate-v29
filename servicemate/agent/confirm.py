"""Yes/no handling for a pending action (Stage 2)."""
from __future__ import annotations


def handle(state, text: str, session) -> str | None:
    """Return the reply, or None if the message is not a yes/no answer."""
    raise NotImplementedError("Stage 2")
