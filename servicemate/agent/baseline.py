"""Fixed-script baseline for Task 3(c): no LLM reasoning, no adaptation.

Switch with --set agent.mode=baseline. Per intent, in order:
- book:   (get_my_pets) -> check_slots -> requested time free ? confirm -> book_grooming
                                                             : "That time isn't available"
- cancel: get_my_bookings -> matching booking ? confirm -> cancel_booking : "not found"
- faq / view_bookings / check_slots: the same fixed workflows as the fast path.
Anything else is not supported. Any tool problem ends the script with an apology.
The first write stops the script (later asks in the same message are dropped).
"""
from __future__ import annotations

from dataclasses import asdict
from uuid import uuid4

from servicemate.agent import templates, workflows
from servicemate.agent.react import WRITE_TOOLS
from servicemate.core.models import Intent, Parsed, Pending, Result, Session, SessionState

NOT_FREE = "That time isn't available."


def run(parsed: Parsed, state: SessionState, session: Session) -> str:
    """Return the reply from the fixed script (a confirm question if a write is prepared)."""
    replies: list[str] = []
    for intent in parsed.intents:
        if intent.type == "book":
            replies.append(_book(intent, state, session))
        elif intent.type == "cancel":
            replies.append(_cancel(intent, state, session))
        elif intent.type in {"faq", "view_bookings", "check_slots"}:
            replies.append(workflows.run(Parsed([intent]), state, session))
        else:
            replies.append("Sorry, I can't do that.")
        if state.pending:
            break
    return " ".join(replies)


def after_write(state: SessionState) -> str:
    """Return the reply after a confirmed write ran (no LLM call), and clear the task."""
    last = next((r for r in reversed(state.turn_results) if r["tool"] in WRITE_TOOLS), None)
    state.scratchpad = []
    state.goals = []
    if last and last["status"] == "ok":
        return templates.write_done(last)
    if last and last["status"] == "refused":
        return f"Sorry, I couldn't do that: {last['error']}"
    return "Sorry, something went wrong. " + templates.nothing_changed()


def _observe(name: str, args: dict, result: Result, state: SessionState) -> None:
    """Keep the read result in the scratchpad so the confirm summary can describe the slot."""
    state.scratchpad.append({"call": {"name": name, "args": args, "call_id": f"base_{name}"},
                             "result": asdict(result)})


def _pause(tool: str, args: dict, state: SessionState) -> str:
    """Save the write as a Pending and return the confirm question."""
    pending = Pending(kind="tool", tool=tool, args=args, idem_key=uuid4().hex,
                      summary=templates.describe_write(tool, args, state))
    state.pending = asdict(pending)
    return templates.confirm_question(pending)


def _book(intent: Intent, state: SessionState, session: Session) -> str:
    if not (intent.service and intent.date and intent.time):
        return templates.ask_for([f for f in ("service", "date", "time") if not getattr(intent, f)])
    pet_id = workflows.find_pet_id(intent.pet, state, session)
    if isinstance(pet_id, Result):
        return workflows.not_ok_reply(pet_id)
    if pet_id is None:
        return templates.ask_for(["pet"])
    args = {"date": intent.date, "service": intent.service, "pet_id": pet_id, "time": intent.time}
    result = workflows.call_tool("check_slots", args, state, session)
    if result.status != "ok":
        return workflows.not_ok_reply(result)
    _observe("check_slots", args, result, state)
    slot = next((s for s in result.data.get("free", []) if s["start"] == intent.time), None)
    if not result.data.get("requested_free") or slot is None:
        return NOT_FREE
    return _pause("book_grooming", {"pet_id": pet_id, "slot_id": slot["slot_id"],
                                    "service": intent.service}, state)


def _cancel(intent: Intent, state: SessionState, session: Session) -> str:
    result = workflows.call_tool("get_my_bookings", {"status": "upcoming"}, state, session)
    if result.status != "ok":
        return workflows.not_ok_reply(result)
    _observe("get_my_bookings", {"status": "upcoming"}, result, state)
    match = [b for b in result.data
             if (intent.booking_ref and b["booking_ref"] == intent.booking_ref)
             or (not intent.booking_ref and intent.date and b["date"] == intent.date
                 and (intent.pet is None or b["pet"].casefold() == intent.pet.casefold()))]
    if len(match) != 1:
        return "I couldn't find that booking."
    return _pause("cancel_booking", {"booking_ref": match[0]["booking_ref"]}, state)
