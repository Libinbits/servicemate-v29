# STUB — owner: C — replace with the real implementation
"""Date and time resolution relative to the session date. Stub: ISO passthrough only."""
from __future__ import annotations

import re


def resolve(text_or_iso: str, session_date: str) -> str | None:
    """Return "YYYY-MM-DD" or None. Stub: only accepts an ISO date."""
    return text_or_iso if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text_or_iso or "") else None


def resolve_time(text: str) -> str | None:
    """Return "HH:MM" or None. Stub: only accepts HH:MM."""
    return text if re.fullmatch(r"\d{2}:\d{2}", text or "") else None
