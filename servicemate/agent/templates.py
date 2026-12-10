"""Fixed reply texts. No LLM calls, no data access: everything comes in as arguments."""
from __future__ import annotations

from datetime import date as Date, datetime, timedelta

from servicemate.config import CFG
from servicemate.core.models import Pending, SessionState

# --- formatting helpers ----------------------------------------------------------


def fmt_date(iso: str) -> str:
    """Return "Mon 21 Dec" for "2026-12-21" (input returned unchanged if not a date)."""
    try:
        d = Date.fromisoformat(iso)
    except (TypeError, ValueError):
        return str(iso)
    return f"{d:%a} {d.day} {d:%b}"


def _clock(hhmm: str) -> tuple[str, str]:
    t = datetime.strptime(hhmm, "%H:%M")
    return f"{t.hour % 12 or 12}:{t.minute:02d}", "am" if t.hour < 12 else "pm"


def fmt_time(hhmm: str) -> str:
    """Return "2:00 pm" for "14:00" (input returned unchanged if not HH:MM)."""
    try:
        clock, half = _clock(hhmm)
    except (TypeError, ValueError):
        return str(hhmm)
    return f"{clock} {half}"


def fmt_range(start: str, minutes: int) -> str:
    """Return "2:00–3:30 pm" for ("14:00", 90); both halves shown if am/pm differ."""
    try:
        end = (datetime.strptime(start, "%H:%M") + timedelta(minutes=minutes)).strftime("%H:%M")
        (c1, h1), (c2, h2) = _clock(start), _clock(end)
    except (TypeError, ValueError):
        return str(start)
    return f"{c1}–{c2} {h2}" if h1 == h2 else f"{c1} {h1}–{c2} {h2}"


def service_name(service: str | None) -> str:
    """Return "full groom" for "full_groom"."""
    return (service or "grooming").replace("_", " ")


# --- greetings and fixed replies ------------------------------------------------------


def greeting(name: str, state: SessionState, facts: list[dict], returning: bool) -> str:
    """Return the opening line: resume a pending action, returning customer, or first visit."""
    if state.pending:
        p = Pending(**state.pending)
        if p.kind == "save_memory":
            return f"Welcome back, {name}! Shall I remember {p.summary}? (yes/no)"
        lead = "You were booking a" if p.tool == "book_grooming" else "You asked me to"
        return f"Welcome back, {name}! {lead} {p.summary}. Shall I confirm it? (yes/no)"
    if returning:
        known = ", ".join(f"{f.get('key')}: {f.get('value')}" for f in facts[:3])
        extra = f" I remember {known}." if known else ""
        return f"Welcome back, {name}!{extra} How can I help today?"
    return (f"Hi {name}, I'm ServiceMate from Pawfect Grooming. I can check free slots, "
            "book or cancel grooming, show your bookings, answer questions about the centre, "
            "and remember your preferences if you like. How can I help?")


def out_of_scope() -> str:
    """Return the polite refusal for requests outside grooming and bookings."""
    return ("Sorry, I can only help with grooming bookings, our services and the centre, "
            "or your saved preferences. I can't help with medical advice, payments or "
            "other topics.")


def out_of_scope_part() -> str:
    """Return the note added when only part of a message was out of scope."""
    return "I can't help with the other part of your message."


def fallback() -> str:
    """Return the reply when the message could not be understood."""
    return ("Sorry, I didn't quite get that. I can check slots, book or cancel grooming, "
            "show your bookings or answer questions about the centre.")


_LABELS = {"pet": "pet", "service": "service (bath, nail trim, haircut or full groom)",
           "date": "date", "time": "time", "booking_ref": "booking reference (like B1234)"}


def ask_for(missing: list[str]) -> str:
    """Return one question asking only for the missing details."""
    if not missing:
        return fallback()
    if set(missing) <= {"date", "time"}:
        return f"Which {' and '.join(m for m in ('date', 'time') if m in missing)} would you like?"
    if missing == ["pet"]:
        return "Which pet is this for?"
    labels = [_LABELS.get(m, m.replace("_", " ")) for m in missing]
    joined = labels[0] if len(labels) == 1 else ", ".join(labels[:-1]) + " and " + labels[-1]
    return f"Could you tell me the {joined}?"


def confirm_question(pending: Pending) -> str:
    """Return "Please confirm: <summary>. Yes or no?"."""
    return f"Please confirm: {pending.summary}. Yes or no?"


def nothing_changed() -> str:
    """Return the reply used when no change was made."""
    return "Nothing has been changed. Is there anything else I can help you with?"


def nothing_pending() -> str:
    """Return the reply to a bare yes/no when nothing is waiting for confirmation."""
    return ("There's nothing waiting for your confirmation right now. "
            "What would you like to do?")


def slots_text(service: str, iso_date: str, time: str | None, data: dict) -> str:
    """Return the free-slot reply built only from a check_slots result (never invented)."""
    free = data.get("free", [])
    day = fmt_date(iso_date)
    if not free:
        return f"Sorry, there are no free slots for a {service_name(service)} on {day}."
    times = ", ".join(f"{fmt_time(s['start'])} ({s['groomer']})" for s in free)
    head = ""
    if time:
        head = (f"Yes, {fmt_time(time)} is free. " if data.get("requested_free")
                else f"Sorry, {fmt_time(time)} isn't free. ")
    return (f"{head}Free slots for a {service_name(service)} on {day}: {times}. "
            "Would you like me to book one?")


def unavailable() -> str:
    """Return the honest reply when a read tool is down."""
    return ("Sorry, I can't check that right now: our system is temporarily unavailable. "
            "Please try again later.")


def remembered() -> str:
    """Return the reply after a memory fact is saved with consent."""
    return "Done, I'll remember that."


# --- describing a write before it runs ------------------------------------------------


def _observed(state: SessionState, tool: str) -> list[tuple[dict, dict]]:
    """Return (call args, ok data) for every ok result of `tool` in the scratchpad."""
    out = []
    for step in state.scratchpad:
        res = step.get("result") or {}
        if step.get("call", {}).get("name") == tool and res.get("status") == "ok":
            out.append((step["call"].get("args") or {}, res.get("data")))
    return out


def _pet_name(state: SessionState, pet_id: str | None) -> str:
    """Return the name of the pet with this id (looked up by id, never guessed from the task)."""
    cached = [(None, state.slots.get("pets") or [])]
    for _, pets in [*_observed(state, "get_my_pets"), *cached]:
        for pet in pets or []:
            if isinstance(pet, dict) and pet.get("pet_id") == pet_id:
                return pet["name"]
    return state.slots.get("pet") or str(pet_id)


def describe_write(tool: str, args: dict, state: SessionState) -> str:
    """Return the human summary of a write, e.g. "full groom for Bruno, Mon 21 Dec, 2:00–3:30 pm with Anu"."""
    if tool == "book_grooming":
        service = args.get("service")
        what = f"{service_name(service)} for {_pet_name(state, args.get('pet_id'))}"
        minutes = CFG["rules"]["service_minutes"].get(service, 0)
        for call_args, data in _observed(state, "check_slots"):
            for slot in (data or {}).get("free", []):
                if slot.get("slot_id") == args.get("slot_id"):
                    return (f"{what}, {fmt_date(call_args.get('date'))}, "
                            f"{fmt_range(slot['start'], minutes or slot['minutes'])} "
                            f"with {slot['groomer']}")
        return f"{what} (slot {args.get('slot_id')})"
    if tool == "cancel_booking":
        ref = args.get("booking_ref")
        for _, bookings in _observed(state, "get_my_bookings"):
            for b in bookings or []:
                if b.get("booking_ref") == ref:
                    return (f"cancel the {service_name(b.get('service'))} for {b.get('pet')} on "
                            f"{fmt_date(b.get('date'))} at {fmt_time(b.get('start'))} ({ref})")
        return f"cancel booking {ref}"
    return f"{tool} {args}"


def write_failed(result: dict) -> str:
    """Return the honest reply for a confirmed write that did not succeed (nothing changed)."""
    action = ("cancel that booking" if result.get("tool") == "cancel_booking"
              else "complete the booking")
    if result.get("status") == "refused":
        return (f"Sorry, I couldn't {action}: {result.get('error')} Nothing has been changed. "
                "Is there anything else I can help you with?")
    return (f"Sorry, our booking system is temporarily unavailable, so I couldn't {action}. "
            "Nothing has been changed. Please try again later.")


def write_done(result: dict) -> str:
    """Return a factual sentence for a write Result (as dict) that returned status "ok"."""
    data = result.get("data") or {}
    if result.get("tool") == "cancel_booking":
        return f"Booking {data.get('booking_ref')} is cancelled."
    return (f"Your {service_name(data.get('service'))} for {data.get('pet')} is booked: "
            f"{fmt_date(data.get('date'))} at {fmt_time(data.get('start'))} with "
            f"{data.get('groomer')} (ref {data.get('booking_ref')}).")
