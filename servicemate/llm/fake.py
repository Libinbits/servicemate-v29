"""Deterministic canned responses for offline runs and tests."""
from __future__ import annotations

import json
import re

from servicemate.core.models import LLMResponse, ToolCall

_PET_NAMES = (
    "Bruno", "Coco", "Milo", "Rocky", "Luna", "Max", "Bella", "Simba",
    "Daisy", "Oscar", "Charlie", "Leo", "Pepper", "Nala",
)
_BOOK = {
    "service": "full_groom",
    "date": "2026-12-21",
    "time": "10:00",
}
_SERVICE_PATTERNS = (
    (r"\bfull\s+groom(?:ing)?\b", "full_groom"),
    (r"\bnail\s*(?:trim|clipping)\b", "nail_trim"),
    (r"\bhair\s*cut\b|\bhaircut\b", "haircut"),
    (r"\bbath\b", "bath"),
)
_DATE_PATTERN = re.compile(
    r"\b(?:today|tomorrow|day after tomorrow|next\s+"
    r"(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday|week)|"
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
    r"jul(?:y)?|aug(?:ust)?|sep(?:tember)?|oct(?:ober)?|nov(?:ember)?|"
    r"dec(?:ember)?)\s+\d{1,2}(?:,?\s+\d{4})?|"
    r"\d{1,2}\s+(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|"
    r"may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:tember)?|oct(?:ober)?|"
    r"nov(?:ember)?|dec(?:ember)?)(?:\s+\d{4})?|\d{4}-\d{2}-\d{2})\b",
    re.IGNORECASE,
)
_TIME_PATTERN = re.compile(
    r"\b(?:at\s+)?(?:[01]?\d(?::[0-5]\d)?\s*[ap]\.?m\.?|"
    r"(?:[01]\d|2[0-3]):[0-5]\d|noon|midnight)\b",
    re.IGNORECASE,
)


def _last(messages: list[dict], role: str) -> dict | None:
    """Return the most recent message with the requested role."""
    return next((message for message in reversed(messages)
                 if message.get("role") == role), None)


def _service(text: str) -> str | None:
    """Return the service explicitly named in text."""
    for pattern, service in _SERVICE_PATTERNS:
        if re.search(pattern, text, re.IGNORECASE):
            return service
    return None


def _pet(text: str) -> str | None:
    """Return a known synthetic pet name explicitly mentioned in text."""
    for name in _PET_NAMES:
        if re.search(rf"\b{re.escape(name)}\b", text, re.IGNORECASE):
            return name
    return None


def _parse_answer(text: str) -> dict:
    """Produce a conservative parse for common synthetic test utterances."""
    lower = text.lower()
    if any(term in lower for term in ("vet", "medical", "diagnos", "medicine",
                                       "payment", "pay", "refund", "weather", "restaurant")):
        return {"intents": [{"type": "out_of_scope"}]}

    intents: list[dict] = []
    date_match = _DATE_PATTERN.search(text)
    time_match = _TIME_PATTERN.search(text)
    common = {
        "pet": _pet(text),
        "service": _service(text),
        "date": date_match.group(0) if date_match else None,
        "time": time_match.group(0).removeprefix("at ").strip() if time_match else None,
    }

    if "book my usual" in lower or "usual booking" in lower:
        intents.append({"type": "book_usual"})
    elif re.search(r"\b(book|schedule|make an appointment|appointment)\b", lower):
        intents.append({"type": "book", **common})
    if re.search(r"\b(cancel|cancellation)\b", lower):
        intents.append({"type": "cancel", "booking_ref": _booking_ref(text), **common})
    if re.search(r"\b(check|find|look for|available|availability)\b", lower) and (
        "slot" in lower or "time" in lower
    ):
        intents.append({"type": "check_slots", **common})
    if re.search(r"\b(show|list|see|view)\b", lower) and "booking" in lower:
        intents.append({"type": "view_bookings"})
    is_memory_recall = bool(re.search(
        r"\b(recall|what do you remember|what have you saved|remember about me)\b", lower
    ))
    if is_memory_recall:
        intents.append({"type": "recall_memory", "query": text})
    if re.search(r"\b(forget|delete)\b", lower):
        match = re.search(r"(?:forget|delete)\s+(?:my\s+)?(.+)", text, re.IGNORECASE)
        intents.append({"type": "forget", "fact": match.group(1).strip() if match else None})
    if re.search(r"\bremember\b", lower) and not is_memory_recall:
        match = re.search(r"remember\s+(.+)", text, re.IGNORECASE)
        intents.append({"type": "save_preference", "fact": match.group(1).strip()
                        if match else None})
    if re.search(r"\b(update|change)\s+my\b", lower):
        intents.append({"type": "update_preference", "fact": text})
    has_faq_cue = re.search(
        r"\b(what|where|when|how|hours|open|price|cost|offer|services)\b", lower
    )
    if (has_faq_cue and not is_memory_recall) or ("?" in text and not intents):
        intents.append({"type": "faq", "query": text})
    if not intents:
        intents.append({"type": "out_of_scope"})
    order_patterns = {
        "book": r"\b(book|schedule|make an appointment|appointment)\b",
        "book_usual": r"\bbook my usual\b",
        "cancel": r"\b(cancel|cancellation)\b",
        "check_slots": r"\b(check|find|look for|available|availability)\b",
        "view_bookings": r"\b(show|list|see|view)\b",
        "forget": r"\b(forget|delete)\b",
        "save_preference": r"\bremember\b",
        "update_preference": r"\b(update|change)\s+my\b",
        "recall_memory": r"\b(recall|what do you remember|what have you saved|remember about me)\b",
        "faq": r"\b(what|where|when|how|hours|open|price|cost|offer|services)\b|\?",
    }

    def position(intent: dict) -> int:
        pattern = order_patterns.get(intent["type"])
        if pattern is None:
            return len(text)
        match = re.search(pattern, text, re.IGNORECASE)
        return match.start() if match else len(text)

    intents.sort(key=position)
    return {"intents": intents}


def _booking_ref(text: str) -> str | None:
    """Extract a synthetic booking reference when present."""
    match = re.search(r"\bB\d{4}\b", text, re.IGNORECASE)
    return match.group(0).upper() if match else None


def _agent_answer(messages: list[dict]) -> tuple[str, ToolCall | None]:
    """Return the existing deterministic booking workflow response."""
    last_tool = _last(messages, "tool")
    if last_tool is None:
        args = {
            "date": _BOOK["date"],
            "service": _BOOK["service"],
            "pet_id": "P001",
            "time": _BOOK["time"],
        }
        return "", ToolCall("check_slots", args, "call_check")
    observation = json.loads(last_tool["content"])
    tool, status, data = observation.get("tool"), observation.get("status"), observation.get("data")
    if status != "ok":
        return "Sorry, that service is unavailable right now. Please try again later.", None
    if tool == "check_slots" and data and data.get("free"):
        slot = data["free"][0]
        args = {"pet_id": "P001", "slot_id": slot["slot_id"], "service": _BOOK["service"]}
        return "", ToolCall("book_grooming", args, "call_book")
    if tool == "book_grooming":
        return (f"{data['pet']}'s {data['service'].replace('_', ' ')} is booked for "
                f"{data['date']} at {data['start']} with {data['groomer']}. "
                f"Your booking reference is {data['booking_ref']}."), None
    if tool == "cancel_booking":
        return f"Booking {data['booking_ref']} is cancelled.", None
    return "Here is what I found: " + json.dumps(data), None


def _repair_answer(messages: list[dict]) -> str:
    """Recover the customer's original utterance from repair context."""
    user = _last(messages, "user")
    if user is None:
        return json.dumps({"intents": []})
    content = user.get("content", "")
    try:
        details = json.loads(content)
    except (TypeError, json.JSONDecodeError):
        details = {}
    utterance = details.get("customer_message", content) if isinstance(details, dict) else content
    return json.dumps(_parse_answer(str(utterance)))


def respond(messages: list[dict], *, kind: str,
            tools: list[dict] | None = None) -> LLMResponse:
    """Return a deterministic response for the given call kind."""
    if kind == "agent":
        text, call = _agent_answer(messages)
    elif kind == "repair":
        text, call = _repair_answer(messages), None
    else:
        user = _last(messages, "user")
        text = json.dumps(_parse_answer(user.get("content", "") if user else ""))
        call = None
    in_tokens = sum(len(str(message.get("content") or "")) for message in messages) // 4 + 10
    out_tokens = len(text) // 4 + (15 if call else 0) + 1
    return LLMResponse(text=text, tool_call=call, prompt_tokens=in_tokens,
                       completion_tokens=out_tokens, latency_ms=0)
