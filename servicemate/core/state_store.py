"""Saves and loads SessionState in the sessions table (Stage 2)."""
from __future__ import annotations


def load_or_create(customer_id, session):
    """Return the SessionState to use (resumed if the latest session has a pending)."""
    raise NotImplementedError("Stage 2")


def save(session, state) -> None:
    """Upsert the state for this session. Returns None."""
    raise NotImplementedError("Stage 2")


def latest_for(customer_id):
    """Return the latest session row for this customer, or None."""
    raise NotImplementedError("Stage 2")
