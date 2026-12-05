# STUB — owner: C — replace with the real implementation
"""Checks the parse output in code. Stub: accepts everything."""
from __future__ import annotations

from servicemate.core.models import Parsed, Session, SessionState


def validate(raw: str, state: SessionState, session: Session) -> tuple[Parsed | None, list[str]]:
    """Return (Parsed or None, list of human-readable errors). Stub: (None, [])."""
    return None, []
