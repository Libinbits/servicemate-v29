"""Booking tools: check slots, list, book, cancel. Writes are idempotent per idem_key."""
from __future__ import annotations

import sqlite3
from contextlib import closing

from servicemate.db import connection
from servicemate.tools import rules
from servicemate.tools.rules import BusinessRuleError

MAX_FREE = 5

_BOOKING_VIEW = (
    "SELECT b.booking_ref, p.name AS pet, b.service, s.date, s.start, s.groomer_id AS groomer, "
    "b.status, p.customer_id FROM bookings b JOIN pets p USING (pet_id) "
    "JOIN slots s USING (slot_id)")


def _owned_pet(conn: sqlite3.Connection, pet_id: str, customer_id: str) -> dict:
    row = conn.execute("SELECT * FROM pets WHERE pet_id = ?", (pet_id,)).fetchone()
    if row is None or row["customer_id"] != customer_id:
        raise BusinessRuleError("I can't find that pet on your account.")
    return dict(row)


def _booking(conn: sqlite3.Connection, where: str, value: str) -> dict | None:
    row = conn.execute(f"{_BOOKING_VIEW} WHERE {where} = ?", (value,)).fetchone()
    return dict(row) if row else None


def _public(booking: dict, *keys: str) -> dict:
    return {k: booking[k] for k in keys}


def _next_ref(conn: sqlite3.Connection) -> str:
    row = conn.execute("SELECT MAX(CAST(SUBSTR(booking_ref, 2) AS INTEGER)) FROM bookings").fetchone()
    return f"B{(row[0] or 1000) + 1:04d}"


def booking_owner(booking_ref: str) -> str | None:
    """Return the customer_id that owns a booking, or None if there is no such booking.

    Not an LLM tool: used by the gateway for the ownership check.
    """
    with closing(connection.get()) as conn:
        b = _booking(conn, "b.booking_ref", booking_ref)
    return b["customer_id"] if b else None


def check_slots(date: str, service: str, pet_id: str, customer_id: str,
                time: str | None = None, now: str | None = None) -> dict:
    """Return {"requested_free": bool, "free": [{"slot_id", "groomer", "start", "minutes"}]}.

    Free slots on `date` that fit the service and pet (large dogs: 90-minute slots only),
    not in the past, at most MAX_FREE, nearest to `time` first.
    """
    with closing(connection.get()) as conn:
        pet = _owned_pet(conn, pet_id, customer_id)
        if now and date < now[:10]:
            raise BusinessRuleError("That date has already passed. Please pick a later date.")
        rows = conn.execute(
            "SELECT slot_id, groomer_id AS groomer, date, start, minutes FROM slots s "
            "WHERE date = ? AND NOT EXISTS (SELECT 1 FROM bookings b "
            "WHERE b.slot_id = s.slot_id AND b.status = 'booked') ORDER BY start, groomer_id",
            (date,)).fetchall()
    free = []
    for r in rows:
        slot = dict(r)
        if now and f"{slot['date']}T{slot['start']}" < now:
            continue
        try:
            rules.check_slot_fits(service, slot, pet)
            rules.check_within_hours(slot["start"], slot["minutes"])
        except BusinessRuleError:
            continue
        free.append(slot)
    if time:
        wanted = rules.to_minutes(time)
        free.sort(key=lambda s: (abs(rules.to_minutes(s["start"]) - wanted), s["start"]))
    return {"requested_free": any(s["start"] == time for s in free),
            "free": [_public(s, "slot_id", "groomer", "start", "minutes") for s in free[:MAX_FREE]]}


def get_my_bookings(customer_id: str, status: str = "upcoming", now: str | None = None) -> list[dict]:
    """Return this customer's bookings: [{"booking_ref", "pet", "service", "date", "start", "groomer", "status"}].

    "upcoming" = status booked and starting at or after `now`; "all" = every booking.
    """
    with closing(connection.get()) as conn:
        rows = conn.execute(f"{_BOOKING_VIEW} WHERE p.customer_id = ? ORDER BY s.date, s.start",
                            (customer_id,)).fetchall()
    out = []
    for r in rows:
        if status == "upcoming" and (r["status"] != "booked" or
                                     (now and f"{r['date']}T{r['start']}" < now)):
            continue
        out.append(_public(dict(r), "booking_ref", "pet", "service", "date", "start",
                           "groomer", "status"))
    return out


def book_grooming(pet_id: str, slot_id: str, service: str, customer_id: str,
                  idem_key: str, now: str) -> dict:
    """Book a slot and return {"booking_ref", "pet", "service", "date", "start", "groomer"}.

    A repeated call with the same idem_key returns the first booking unchanged (no new row).
    Raises BusinessRuleError when a rule is broken or the slot is no longer free.
    """
    keys = ("booking_ref", "pet", "service", "date", "start", "groomer")
    with closing(connection.get()) as conn:
        done = _booking(conn, "b.idem_key", idem_key)
        if done:
            return _public(done, *keys)
        pet = _owned_pet(conn, pet_id, customer_id)
        row = conn.execute("SELECT * FROM slots WHERE slot_id = ?", (slot_id,)).fetchone()
        if row is None:
            raise BusinessRuleError("I can't find that slot. Please check the free slots again.")
        slot = dict(row)
        rules.check_not_past(slot["date"], slot["start"], now)
        rules.check_within_hours(slot["start"], slot["minutes"])
        rules.check_slot_fits(service, slot, pet)
        if conn.execute("SELECT 1 FROM bookings WHERE slot_id = ? AND status = 'booked'",
                        (slot_id,)).fetchone():
            raise BusinessRuleError("Sorry, that slot has just been taken. Please pick another time.")
        rules.check_no_overlap(conn, pet_id, slot)
        rules.check_active_limit(conn, pet_id, now)
        ref = _next_ref(conn)
        try:
            conn.execute("INSERT INTO bookings VALUES (?, ?, ?, ?, 'booked', ?, ?)",
                         (ref, pet_id, slot_id, service, idem_key, now))
            conn.commit()
        except sqlite3.IntegrityError:
            conn.rollback()
            done = _booking(conn, "b.idem_key", idem_key)
            if done is None:
                raise
            return _public(done, *keys)
        return _public(_booking(conn, "b.booking_ref", ref), *keys)


def cancel_booking(booking_ref: str, customer_id: str, idem_key: str | None, now: str) -> dict:
    """Cancel a booking and return {"booking_ref", "status": "cancelled"}.

    Cancelling an already-cancelled booking returns it unchanged (idempotent).
    Raises BusinessRuleError if it is not this customer's booking or it is too late to cancel.
    """
    with closing(connection.get()) as conn:
        b = _booking(conn, "b.booking_ref", booking_ref)
        if b is None or b["customer_id"] != customer_id:
            raise BusinessRuleError(f"I can't find booking {booking_ref} on your account.")
        if b["status"] == "cancelled":
            return {"booking_ref": booking_ref, "status": "cancelled"}
        rules.check_cancel_cutoff(b, now)
        conn.execute("UPDATE bookings SET status = 'cancelled' WHERE booking_ref = ?",
                     (booking_ref,))
        conn.commit()
    return {"booking_ref": booking_ref, "status": "cancelled"}
