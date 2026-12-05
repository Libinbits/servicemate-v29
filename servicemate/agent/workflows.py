"""Fixed flows for one read-only intent: gateway call(s) + a template. No LLM call."""
from __future__ import annotations

from dataclasses import asdict

from servicemate.agent import templates as t
from servicemate.core.models import Intent, Parsed, Result, Session, SessionState
from servicemate.tools import gateway


def run(parsed: Parsed, state: SessionState, session: Session) -> str:
    """Return the reply for one read-only intent (faq, view_bookings or check_slots)."""
    intent = parsed.intents[0]
    if intent.type == "faq":
        return _faq(intent, state, session)
    if intent.type == "view_bookings":
        return _bookings(state, session)
    if intent.type == "check_slots":
        return _slots(intent, state, session)
    return t.fallback()


def call_tool(tool: str, args: dict, state: SessionState, session: Session) -> Result:
    """Call one tool through the gateway and record the result for this turn."""
    result = gateway.call(tool, args, session, state)
    state.turn_results.append(asdict(result))
    return result


def not_ok_reply(result: Result) -> str:
    """Return the honest reply for a result that is not ok."""
    if result.status == "unavailable":
        return t.unavailable()
    if result.status == "refused":
        return f"Sorry, I can't do that: {result.error}"
    return "Sorry, something went wrong on my side. Please try again."


def _faq(intent: Intent, state: SessionState, session: Session) -> str:
    result = call_tool("get_faq", {"query": intent.query or ""}, state, session)
    if result.status != "ok":
        return not_ok_reply(result)
    if not result.data:
        return ("Sorry, I don't have an answer to that. You can ask about opening hours, "
                "services and prices, or our policies.")
    return result.data["answer"]


def _bookings(state: SessionState, session: Session) -> str:
    result = call_tool("get_my_bookings", {"status": "upcoming"}, state, session)
    if result.status != "ok":
        return not_ok_reply(result)
    if not result.data:
        return "You have no upcoming bookings."
    lines = [f"- {b['booking_ref']}: {t.service_name(b['service'])} for {b['pet']}, "
             f"{t.fmt_date(b['date'])} at {t.fmt_time(b['start'])} with {b['groomer']}"
             for b in result.data]
    return "Your upcoming bookings:\n" + "\n".join(lines)


def find_pet_id(name: str | None, state: SessionState, session: Session) -> str | Result | None:
    """Return the pet_id for `name` (or the only pet), a non-ok Result, or None if unknown."""
    pets = state.slots.get("pets")
    if not pets:
        result = call_tool("get_my_pets", {}, state, session)
        if result.status != "ok":
            return result
        pets = state.slots["pets"] = result.data
    if name is None and len(pets) == 1:
        return pets[0]["pet_id"]
    for pet in pets:
        if name and pet["name"].casefold() == name.casefold():
            return pet["pet_id"]
    return None


def _slots(intent: Intent, state: SessionState, session: Session) -> str:
    missing = [f for f in ("service", "date") if not getattr(intent, f)]
    if missing:
        return t.ask_for(missing)
    pet_id = find_pet_id(intent.pet, state, session)
    if isinstance(pet_id, Result):
        return not_ok_reply(pet_id)
    if pet_id is None:
        return t.ask_for(["pet"])
    args = {"date": intent.date, "service": intent.service, "pet_id": pet_id}
    if intent.time:
        args["time"] = intent.time
    result = call_tool("check_slots", args, state, session)
    if result.status != "ok":
        return not_ok_reply(result)
    free = result.data.get("free", [])
    day = t.fmt_date(intent.date)
    if not free:
        return f"Sorry, there are no free slots for a {t.service_name(intent.service)} on {day}."
    times = ", ".join(f"{t.fmt_time(s['start'])} ({s['groomer']})" for s in free)
    head = ""
    if intent.time:
        head = (f"Yes, {t.fmt_time(intent.time)} is free. " if result.data.get("requested_free")
                else f"Sorry, {t.fmt_time(intent.time)} isn't free. ")
    return (f"{head}Free slots for a {t.service_name(intent.service)} on {day}: {times}. "
            "Would you like me to book one?")
