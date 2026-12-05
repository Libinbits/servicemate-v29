"""Our own ReAct loop: think -> tool -> observe (Stage 3)."""
from __future__ import annotations


def run(parsed, state, session) -> str:
    """Return the reply after running the loop (or a confirm question for a write)."""
    raise NotImplementedError("Stage 3")
