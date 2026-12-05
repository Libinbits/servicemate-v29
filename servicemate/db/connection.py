# STUB — owner: B — replace with the real implementation
"""SQLite connection helper."""
from __future__ import annotations

import sqlite3

from servicemate.config import CFG, path


def get() -> sqlite3.Connection:
    """Return a connection to the app database (Row factory, foreign keys on)."""
    db = path(CFG["app"]["db_path"])
    db.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn
