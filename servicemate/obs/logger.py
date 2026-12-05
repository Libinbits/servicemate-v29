"""JSONL run log: one line per LLM call, tool attempt and event (Stage 2)."""
from __future__ import annotations


def set_turn(turn: int) -> None:
    """Set the turn number written on following lines. Returns None."""
    raise NotImplementedError("Stage 2")


def llm(session, kind, prompt, model, in_tok, out_tok, ms) -> None:
    """Write one llm line. Returns None."""
    raise NotImplementedError("Stage 2")


def tool(session, tool, attempt, status, error=None) -> None:
    """Write one tool-attempt line. Returns None."""
    raise NotImplementedError("Stage 2")


def event(session, name, **fields) -> None:
    """Write one event line. Returns None."""
    raise NotImplementedError("Stage 2")
