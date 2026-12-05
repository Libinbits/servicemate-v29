# STUB — owner: C — replace with the real implementation
"""Deterministic canned LLM answers for --fake runs and tests.

Answers depend only on the messages, so a restarted process gives the same answer.
"""
from __future__ import annotations

import json

from servicemate.core.models import LLMResponse, ToolCall

BOOK = {"type": "book", "pet": "Bruno", "service": "full_groom",
        "date": "2026-12-21", "time": "10:00"}


def _last(messages: list[dict], role: str) -> dict | None:
    return next((m for m in reversed(messages) if m.get("role") == role), None)


def _parse_answer(text: str) -> dict:
    t = text.lower()
    if "booking" in t and ("my" in t or "show" in t):
        return {"intents": [{"type": "view_bookings"}], "missing": []}
    if "book" in t:
        return {"intents": [dict(BOOK)], "missing": []}
    if t.strip() in {"yes", "y", "yes please", "ok"}:
        return {"intents": [], "missing": []}
    if "open" in t or "hours" in t or "?" in t:
        return {"intents": [{"type": "faq", "query": text}], "missing": []}
    return {"intents": [{"type": "out_of_scope"}], "missing": []}


def _agent_answer(messages: list[dict]) -> tuple[str, ToolCall | None]:
    tool_msg = _last(messages, "tool")
    if tool_msg is None:
        args = {"date": BOOK["date"], "service": BOOK["service"], "pet_id": "P001",
                "time": BOOK["time"]}
        return "", ToolCall("check_slots", args, "call_1")
    obs = json.loads(tool_msg["content"])
    tool, status, data = obs.get("tool"), obs.get("status"), obs.get("data")
    if status != "ok":
        return "Sorry, I couldn't do that right now. Please try again later.", None
    if tool == "check_slots" and data["free"]:
        slot = data["free"][0]
        args = {"pet_id": "P001", "slot_id": slot["slot_id"], "service": BOOK["service"]}
        return "", ToolCall("book_grooming", args, "call_2")
    if tool == "book_grooming":
        return (f"Done! {data['pet']}'s {data['service'].replace('_', ' ')} is booked for "
                f"{data['date']} at {data['start']} with {data['groomer']}. "
                f"Your booking ref is {data['booking_ref']}."), None
    if tool == "cancel_booking":
        return f"Booking {data['booking_ref']} is cancelled.", None
    return "Here is what I found: " + json.dumps(data), None


def respond(messages: list[dict], *, kind: str, tools: list[dict] | None = None) -> LLMResponse:
    """Return a canned LLMResponse for this kind of call (fake token counts, 0 ms)."""
    if kind == "agent":
        text, call = _agent_answer(messages)
    else:
        user = _last(messages, "user")
        text, call = json.dumps(_parse_answer(user["content"] if user else "")), None
    in_tok = sum(len(str(m.get("content") or "")) for m in messages) // 4 + 10
    out_tok = len(text) // 4 + (15 if call else 0) + 1
    return LLMResponse(text=text, tool_call=call, prompt_tokens=in_tok,
                       completion_tokens=out_tok, latency_ms=0)
