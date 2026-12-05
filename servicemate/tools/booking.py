# STUB — owner: B — replace with the real implementation
"""Booking tools. Hard-coded data for now: 2 free slots, a fixed booking ref."""
from __future__ import annotations

_FREE = [("Anu", "14:00", 90), ("Ravi", "16:00", 90)]


def _slot_id(date: str, groomer: str, start: str) -> str:
    return f"SL-{date}-{start.replace(':', '')}-{groomer}"


def check_slots(date: str, service: str, pet_id: str, customer_id: str,
                time: str | None = None) -> dict:
    """Return {"requested_free": bool, "free": [{"slot_id", "groomer", "start", "minutes"}]}."""
    free = [{"slot_id": _slot_id(date, g, s), "groomer": g, "start": s, "minutes": m}
            for g, s, m in _FREE]
    return {"requested_free": any(f["start"] == time for f in free), "free": free}


def get_my_bookings(customer_id: str, status: str = "upcoming", now: str | None = None) -> list[dict]:
    """Return this customer's bookings: [{"booking_ref", "pet", "service", "date", "start", "groomer", "status"}]."""
    if customer_id != "C001":
        return []
    return [{"booking_ref": "B1001", "pet": "Bruno", "service": "bath", "date": "2026-12-04",
             "start": "11:00", "groomer": "Anu", "status": "booked"}]


def book_grooming(pet_id: str, slot_id: str, service: str, customer_id: str,
                  idem_key: str | None = None, now: str | None = None) -> dict:
    """Return the new booking: {"booking_ref", "pet", "service", "date", "start", "groomer"}."""
    _, y, m, d, hhmm, groomer = slot_id.split("-")
    return {"booking_ref": "B9999", "pet": "Bruno", "service": service,
            "date": f"{y}-{m}-{d}", "start": f"{hhmm[:2]}:{hhmm[2:]}", "groomer": groomer}


def cancel_booking(booking_ref: str, customer_id: str, idem_key: str | None = None,
                   now: str | None = None) -> dict:
    """Return {"booking_ref", "status": "cancelled"}."""
    return {"booking_ref": booking_ref, "status": "cancelled"}
