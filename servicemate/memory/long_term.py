# STUB — owner: D — replace with the real implementation
"""Long-term memory (facts across sessions). Stub: stores nothing."""
from __future__ import annotations

from servicemate.core.models import Session, SessionState


def save(customer_id: str, facts: list[dict], session: Session) -> None:
    """Upsert facts for this customer. Returns None. Stub: no-op."""
    return None


def forget(customer_id: str, key: str) -> int:
    """Delete a fact everywhere. Returns rows removed. Stub: 0."""
    return 0


def recall(customer_id: str, query: str, k: int = 5) -> list[dict]:
    """Return up to k ranked facts for this customer. Stub: []."""
    return []


def list_all(customer_id: str) -> list[dict]:
    """Return every stored fact for this customer. Stub: []."""
    return []


def offer_new_facts(state: SessionState, session: Session) -> str | None:
    """Return a "Shall I remember...?" question, or None. Stub: None."""
    return None
