# STUB — owner: D — replace with the real implementation
"""Builds the chat messages for one LLM call. Stub: no token budget, nothing is cut."""
from __future__ import annotations

import json
from dataclasses import asdict, is_dataclass

from servicemate.core.models import Session, SessionState


def _scratchpad_messages(state: SessionState) -> list[dict]:
    out: list[dict] = []
    for i, step in enumerate(state.scratchpad):
        call, result = step["call"], step["result"]
        if is_dataclass(result):
            result = asdict(result)
        call_id = call.get("call_id") or f"call_{i}"
        out.append({"role": "assistant", "content": None, "tool_calls": [{
            "id": call_id, "type": "function",
            "function": {"name": call["name"], "arguments": json.dumps(call["args"])}}]})
        out.append({"role": "tool", "tool_call_id": call_id, "content": json.dumps(result)})
    return out


def build(kind: str, state: SessionState, session: Session, text: str | None = None) -> list[dict]:
    """Return [system, history..., scratchpad..., user] for this kind of call (no cutting)."""
    system = (f"You are ServiceMate, the assistant of Pawfect Grooming ({kind}). "
              f"Today is {session.date}. Customer: {session.customer_id}. "
              f"Goals: {json.dumps(state.goals)}. Collected details: {json.dumps(state.slots)}.")
    messages = [{"role": "system", "content": system}, *state.history]
    if kind == "agent":
        messages += _scratchpad_messages(state)
    if text is not None:
        messages.append({"role": "user", "content": text})
    return messages
