# STUB — owner: B — replace with the real implementation
"""Create the database: python -m servicemate.db.seed --reset"""
from __future__ import annotations

import argparse
from pathlib import Path

from servicemate.config import CFG, path
from servicemate.db import connection

SCHEMA_DIR = Path(__file__).resolve().parent / "schema"


def reset() -> None:
    """Delete the DB file, run every schema/*.sql in order, insert stub data. Returns None."""
    db = path(CFG["app"]["db_path"])
    if db.exists():
        db.unlink()
    conn = connection.get()
    for sql_file in sorted(SCHEMA_DIR.glob("*.sql")):
        conn.executescript(sql_file.read_text(encoding="utf-8"))
    conn.execute("INSERT INTO customers VALUES ('C001', 'Asha', '+91-90000-00001')")
    conn.execute("INSERT INTO pets VALUES ('P001', 'C001', 'Bruno', 'dog', 'large')")
    conn.commit()
    conn.close()


def main() -> None:
    """CLI entry point. Returns None."""
    ap = argparse.ArgumentParser(description="Seed the ServiceMate database")
    ap.add_argument("--reset", action="store_true", help="delete and recreate the DB")
    args = ap.parse_args()
    if args.reset:
        reset()
        print(f"Seeded {path(CFG['app']['db_path'])}")
    else:
        print("Nothing to do. Use --reset.")


if __name__ == "__main__":
    main()
