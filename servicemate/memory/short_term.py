# STUB — owner: D — replace with the real implementation
"""Short-term memory (this session). Stub: append only."""
from __future__ import annotations

from servicemate.core.models import SessionState


def add_turn(state: SessionState, user: str, assistant: str) -> None:
    """Append the user and assistant messages to state.history. Returns None."""
    state.history.append({"role": "user", "content": user})
    state.history.append({"role": "assistant", "content": assistant})
