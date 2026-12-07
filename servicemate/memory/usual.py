"""Derive a customer's usual grooming booking."""
from __future__ import annotations

from collections import Counter

from servicemate.db import connection
from servicemate.memory import long_term


def usual_booking(customer_id: str) -> dict | None:
    """Return the most frequent pet/service/groomer plus a saved time preference."""
    with connection.get() as conn:
        bookings = conn.execute(
            "SELECT p.name AS pet, b.service, s.groomer_id AS groomer, s.start "
            "FROM bookings b "
            "JOIN pets p ON p.pet_id = b.pet_id "
            "JOIN slots s ON s.slot_id = b.slot_id "
            "WHERE p.customer_id = ? AND b.status = 'booked'",
            (customer_id,),
        ).fetchall()

    if not bookings:
        return None

    pet = _most_frequent(str(row["pet"]) for row in bookings)
    service = _most_frequent(str(row["service"]) for row in bookings)
    groomer = _most_frequent(str(row["groomer"]) for row in bookings)

    facts = long_term.list_all(customer_id)
    fact_by_key = {fact["key"]: fact["value"] for fact in facts}
    saved_groomer = fact_by_key.get("groomer_pref")
    time_pref = fact_by_key.get("time_pref")

    if saved_groomer:
        groomer = str(saved_groomer)
    if not time_pref:
        starts = [str(row["start"]) for row in bookings]
        time_pref = _time_bucket(starts)

    if not pet or not service:
        return None
    return {
        "pet": pet,
        "service": service,
        "groomer": groomer,
        "time_pref": time_pref,
    }


def _most_frequent(values) -> str | None:
    """Return the most frequent value, choosing the first on ties."""
    counts = Counter(values)
    if not counts:
        return None
    return counts.most_common(1)[0][0]


def _time_bucket(starts: list[str]) -> str | None:
    """Map booking start times to morning, afternoon or evening."""
    buckets: list[str] = []
    for start in starts:
        try:
            hour = int(start.split(":", 1)[0])
        except (TypeError, ValueError):
            continue
        buckets.append("Morning" if hour < 12 else "Afternoon" if hour < 17 else "Evening")
    return _most_frequent(buckets)
