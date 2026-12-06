"""Resolve customer date and time expressions."""
from __future__ import annotations

import re
from datetime import date, datetime, time

import dateparser


def resolve(text_or_iso: str, session_date: str) -> str | None:
    """Return a date as YYYY-MM-DD relative to the session date, or None."""
    value = (text_or_iso or "").strip()
    if not value:
        return None
    try:
        base_date = date.fromisoformat(session_date)
    except ValueError as exc:
        raise ValueError(f"session_date must be YYYY-MM-DD: {session_date!r}") from exc
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError:
        pass
    parsed = dateparser.parse(
        value,
        settings={
            "RELATIVE_BASE": datetime.combine(base_date, time.min),
            "PREFER_DATES_FROM": "future",
            "RETURN_AS_TIMEZONE_AWARE": False,
        },
    )
    return parsed.date().isoformat() if parsed else None


def resolve_time(text: str) -> str | None:
    """Return a time as HH:MM, or None when the text is not a time."""
    value = (text or "").strip().lower().removeprefix("at ").strip()
    if value in {"noon", "midday"}:
        return "12:00"
    if value == "midnight":
        return "00:00"

    match = re.fullmatch(r"([01]?\d|2[0-3]):([0-5]\d)", value)
    if match:
        return f"{int(match.group(1)):02d}:{match.group(2)}"

    match = re.fullmatch(r"(1[0-2]|0?[1-9])(?::([0-5]\d))?\s*([ap])\.?m\.?", value)
    if not match:
        return None
    hour = int(match.group(1)) % 12
    if match.group(3) == "p":
        hour += 12
    return f"{hour:02d}:{match.group(2) or '00'}"
