"""JSONL run log: one line per LLM call, tool attempt and event.

File: <app.log_dir>/<exp>.jsonl (the "final" experiment writes run.jsonl).
Every line carries ts, exp, case, session, cust (hashed), date, turn, config_hash.
Free-text values go through memory.privacy.mask before they are written.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from servicemate.config import CFG, config_hash, path
from servicemate.core.models import Session
from servicemate.memory import privacy

_turn = 0


def set_turn(turn: int) -> None:
    """Set the turn number written on the following lines. Returns None."""
    global _turn
    _turn = turn


def hash_customer(customer_id: str) -> str:
    """Return the log form of a customer ID: "h:" + 4 hex chars."""
    return "h:" + hashlib.sha256(customer_id.encode()).hexdigest()[:4]


def log_file(exp: str) -> Path:
    """Return the log file path for an experiment."""
    name = "run.jsonl" if exp == "final" else f"{exp}.jsonl"
    return path(CFG["app"]["log_dir"]) / name


def _clean(value: Any) -> Any:
    if isinstance(value, str):
        return privacy.mask(value)
    if isinstance(value, dict):
        return {k: _clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_clean(v) for v in value]
    return value


def _write(session: Session, event: str, fields: dict) -> None:
    line = {
        "ts": session.now, "exp": session.exp, "case": session.case, "session": session.id,
        "cust": hash_customer(session.customer_id), "date": session.date, "turn": _turn,
        "config_hash": config_hash(), "event": event, **_clean(fields),
    }
    f = log_file(session.exp)
    f.parent.mkdir(parents=True, exist_ok=True)
    with open(f, "a", encoding="utf-8") as out:
        out.write(json.dumps(line, ensure_ascii=False, default=str) + "\n")


def llm(session: Session, kind: str, prompt: str, model: str, in_tok: int, out_tok: int,
        ms: int, **extra: Any) -> None:
    """Write one "llm" line for one LLM call. Returns None."""
    _write(session, "llm", {"kind": kind, "model": model, "prompt": prompt,
                            "in_tok": in_tok, "out_tok": out_tok, "ms": ms, **extra})


def tool(session: Session, tool: str, attempt: int, status: str, error: str | None = None,
         **extra: Any) -> None:
    """Write one "tool" line for one tool attempt. Returns None."""
    _write(session, "tool", {"tool": tool, "attempt": attempt, "status": status,
                             "error": error, **extra})


def event(session: Session, name: str, **fields: Any) -> None:
    """Write one line for any other event (route, guard, turn, ...). Returns None."""
    _write(session, name, fields)
