"""Privacy helpers for masking and customer-scoped memory answers."""
from __future__ import annotations

import re

from servicemate.db import connection


_EMAIL_RE = re.compile(r"\b[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_PHONE_RE = re.compile(
    r"(?<!\d)(?:"
    r"\+?\d{1,3}[\s.-]\d{5,6}[\s.-]\d{4,6}|"
    r"\+?\d{10,12}|"
    r"(?:\d{3,5}[\s.-]){1,2}\d{4,6}"
    r")(?!\d)"
)


def mask(text: str) -> str:
    """Replace emails, phone numbers and known customer names with safe placeholders."""
    if not text:
        return text

    masked = _EMAIL_RE.sub("[email]", text)
    masked = _PHONE_RE.sub("[phone]", masked)

    with connection.get() as conn:
        names = conn.execute("SELECT name FROM customers").fetchall()
    for row in names:
        name = str(row["name"]).strip()
        if name:
            masked = re.sub(rf"\b{re.escape(name)}\b", "[name]", masked,
                            flags=re.IGNORECASE)
    return masked


def remember_answer(customer_id: str) -> str:
    """Build a truthful memory answer using only this customer's facts and bookings."""
    from servicemate.memory.long_term import list_all

    facts = list_all(customer_id)

    with connection.get() as conn:
        bookings = conn.execute(
            "SELECT b.booking_ref, b.service, b.status, s.date, s.start, g.name AS groomer, "
            "p.name AS pet "
            "FROM bookings b "
            "JOIN slots s ON s.slot_id = b.slot_id "
            "JOIN groomers g ON g.groomer_id = s.groomer_id "
            "JOIN pets p ON p.pet_id = b.pet_id "
            "WHERE p.customer_id = ? "
            "ORDER BY s.date DESC, s.start DESC",
            (customer_id,),
        ).fetchall()

    if not facts and not bookings:
        return "Nothing yet"

    parts: list[str] = []
    if facts:
        fact_text = "; ".join(
            f"{fact['key'].replace('_', ' ')}: {fact['value']}"
            for fact in facts
        )
        parts.append(f"Stored preferences: {fact_text}")

    if bookings:
        booking_text = "; ".join(
            f"{row['pet']} {row['service']} on {row['date']} at {row['start']} "
            f"with {row['groomer']} ({row['status']})"
            for row in bookings
        )
        parts.append(f"Past bookings: {booking_text}")

    return " | ".join(parts)
