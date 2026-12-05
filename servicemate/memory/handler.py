# STUB — owner: D — replace with the real implementation
"""Memory intents: save/update preference, forget, recall. Stub."""
from __future__ import annotations

from servicemate.core.models import Parsed, Session, SessionState


def handle(parsed: Parsed, state: SessionState, session: Session) -> str:
    """Return the reply for memory intents. Stub: fixed text."""
    return "Memory isn't ready yet."
