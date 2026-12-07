"""Short-term memory for the current session."""
from __future__ import annotations

import json

from servicemate.config import CFG, path
from servicemate.core.models import Session, SessionState
from servicemate.db import connection
from servicemate.llm import client


def add_turn(state: SessionState, user: str, assistant: str) -> None:
    """Append one user/assistant turn and refresh a summary every four turns."""
    state.history.append({"role": "user", "content": user})
    state.history.append({"role": "assistant", "content": assistant})

    turns = len(state.history) // 2
    if turns > 0 and turns % 4 == 0:
        latest = state.history[-8:]
        local_summary = " ".join(
            str(turn.get("content", "")).strip()
            for turn in latest
            if turn.get("content")
        )
        if local_summary:
            state.summary = local_summary


def render(state: SessionState) -> list[dict]:
    """Render short-term history using the configured window or summary strategy."""
    strategy = CFG["memory"].get("short_term", "window")
    if strategy == "summary":
        messages: list[dict] = []
        if state.summary:
            messages.append({"role": "system", "content": f"Conversation summary: {state.summary}"})
        messages.extend(state.history[-4:])
        return messages

    window_turns = int(CFG["memory"].get("window_turns", 6))
    return state.history[-(window_turns * 2):]


def refresh_summary(state: SessionState, session: Session | None = None) -> str:
    """Refresh state.summary from the window and log the summary LLM call."""
    if session is None:
        return state.summary

    prompt_file = path("prompts/summarize.md")
    try:
        prompt = prompt_file.read_text(encoding="utf-8")
    except OSError:
        prompt = "Summarize the customer's conversation while preserving booking details."

    history = render(state) if CFG["memory"].get("short_term") == "summary" else state.history[-8:]
    messages = [{"role": "system", "content": prompt}, *history]
    response = client.chat(messages, kind="summary", session=session)
    summary = response.text.strip()
    if summary:
        state.summary = summary
    return state.summary


def save_session_summary(state: SessionState, session: Session) -> None:
    """Save the session summary, or summarize the window, at session end."""
    summary = state.summary.strip()
    if not summary:
        summary = " ".join(
            str(turn.get("content", "")).strip()
            for turn in state.history[-12:]
            if turn.get("content")
        )
    if not summary:
        return

    with connection.get() as conn:
        conn.execute(
            "INSERT INTO session_summaries (session_id, customer_id, summary) "
            "VALUES (?, ?, ?) ON CONFLICT(session_id) DO UPDATE SET "
            "customer_id = excluded.customer_id, summary = excluded.summary",
            (session.id, session.customer_id, summary),
        )
