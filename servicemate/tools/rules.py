"""Business rules. Each check raises BusinessRuleError with a customer-friendly reason.

Limits come from CFG["rules"]. Times are "HH:MM", dates "YYYY-MM-DD", now "YYYY-MM-DDTHH:MM".
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta

from servicemate.config import CFG


class BusinessRuleError(Exception):
    """A booking/cancel request breaks a business rule (never retried)."""


def to_minutes(hhmm: str) -> int:
    """Return minutes after midnight for "HH:MM"."""
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def _at(day: str, start: str) -> datetime:
    return datetime.fromisoformat(f"{day}T{start}")


def check_within_hours(start: str, minutes: int) -> None:
    """Raise unless start..start+minutes lies within opening hours. Returns None."""
    rules = CFG["rules"]
    if to_minutes(start) < to_minutes(rules["open"]) or \
            to_minutes(start) + minutes > to_minutes(rules["close"]):
        raise BusinessRuleError(
            f"We are open {rules['open']}-{rules['close']}, so that time doesn't fit.")


def check_not_past(day: str, start: str, now: str) -> None:
    """Raise if the appointment would start before the session clock. Returns None."""
    if _at(day, start) < datetime.fromisoformat(now):
        raise BusinessRuleError("That time has already passed. Please pick a later time.")


def check_slot_fits(service: str, slot: dict, pet: dict) -> None:
    """Raise if the service is longer than the slot, or a large dog gets a short slot. Returns None."""
    rules = CFG["rules"]
    minutes = rules["service_minutes"][service]
    if pet["size"] == "large" and slot["minutes"] != rules["large_dog_slot_minutes"]:
        raise BusinessRuleError(
            f"{pet['name']} is a large dog, so we need a "
            f"{rules['large_dog_slot_minutes']}-minute slot for any service.")
    if minutes > slot["minutes"]:
        raise BusinessRuleError(
            f"A {service.replace('_', ' ')} takes {minutes} minutes, "
            f"which doesn't fit in a {slot['minutes']}-minute slot.")


def check_active_limit(conn: sqlite3.Connection, pet_id: str, now: str) -> None:
    """Raise if the pet already has the maximum number of upcoming bookings. Returns None."""
    limit = CFG["rules"]["max_active_bookings_per_pet"]
    rows = conn.execute(
        "SELECT s.date, s.start FROM bookings b JOIN slots s USING (slot_id) "
        "WHERE b.pet_id = ? AND b.status = 'booked'", (pet_id,)).fetchall()
    upcoming = [r for r in rows if _at(r["date"], r["start"]) >= datetime.fromisoformat(now)]
    if len(upcoming) >= limit:
        raise BusinessRuleError(
            f"This pet already has {limit} upcoming bookings, which is our limit. "
            "Please cancel one first or book after one has taken place.")


def check_no_overlap(conn: sqlite3.Connection, pet_id: str, slot: dict) -> None:
    """Raise if the pet already has a booking that overlaps this slot. Returns None."""
    start, end = to_minutes(slot["start"]), to_minutes(slot["start"]) + slot["minutes"]
    rows = conn.execute(
        "SELECT s.start, s.minutes FROM bookings b JOIN slots s USING (slot_id) "
        "WHERE b.pet_id = ? AND b.status = 'booked' AND s.date = ?",
        (pet_id, slot["date"])).fetchall()
    for r in rows:
        other = to_minutes(r["start"])
        if other < end and start < other + r["minutes"]:
            raise BusinessRuleError(
                f"This pet already has a booking at {r['start']} that day, "
                "so it can't be in two places at once.")


def check_cancel_cutoff(booking: dict, now: str) -> None:
    """Raise if the appointment starts in less than the cancel cutoff (or is past). Returns None."""
    hours = CFG["rules"]["cancel_cutoff_hours"]
    starts = _at(booking["date"], booking["start"])
    if starts - datetime.fromisoformat(now) < timedelta(hours=hours):
        raise BusinessRuleError(
            f"Bookings can only be cancelled at least {hours} hours before the appointment, "
            "so I can't cancel this one.")
