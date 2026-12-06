"""Saves and loads SessionState as JSON in the sessions table.

Only the sessions table is touched here (not a domain table).
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import closing

from servicemate.core.models import Session, SessionState
from servicemate.db import connection


def new_session_id() -> str:
    """Return the next unused session ID, "S<n>"."""
    with closing(connection.get()) as conn, conn:
        rows = conn.execute("SELECT session_id FROM sessions").fetchall()
    numbers = [int(r["session_id"][1:]) for r in rows if r["session_id"][1:].isdigit()]
    return f"S{max(numbers, default=0) + 1}"


def latest_for(customer_id: str) -> sqlite3.Row | None:
    """Return this customer's most recently started session row, or None.

    Ordered by insertion (rowid), not by updated_at: session dates come from --date and
    can go backwards between runs, and a resumed session never gets a new row.
    """
    with closing(connection.get()) as conn, conn:
        return conn.execute(
            "SELECT * FROM sessions WHERE customer_id = ? "
            "ORDER BY rowid DESC LIMIT 1", (customer_id,)).fetchone()


def load_or_create(customer_id: str, session: Session) -> SessionState:
    """Return the state to use for this session.

    If the customer's latest session still has a pending action, its ID is reused
    (session.id is changed in place) and its state is returned. Otherwise a fresh
    state is created and saved under session.id.
    """
    row = latest_for(customer_id)
    if row is not None:
        saved = json.loads(row["state_json"])
        if saved.get("pending"):
            session.id = row["session_id"]
            return SessionState.from_dict(saved)
    state = SessionState()
    save(session, state)
    return state


def save(session: Session, state: SessionState) -> None:
    """Insert or update the state of this session (updated_at = session.now). Returns None."""
    blob = json.dumps(state.to_dict(), ensure_ascii=False, default=str)
    with closing(connection.get()) as conn, conn:
        conn.execute(
            "INSERT INTO sessions (session_id, customer_id, session_date, started_at, "
            "updated_at, state_json) VALUES (?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(session_id) DO UPDATE SET updated_at = excluded.updated_at, "
            "state_json = excluded.state_json",
            (session.id, session.customer_id, session.date, session.now, session.now, blob))
