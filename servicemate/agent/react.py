"""Our own ReAct loop: think -> tool -> observe, one LLM call per step.

The LLM only proposes a tool call; this module decides what happens:
- read tools run through the gateway and the observation goes into state.scratchpad;
- write tools are never run here: they are saved as a Pending and the customer is asked
  to confirm (agent/confirm.py runs them after a yes);
- fallback: if the goal is a booking, check_slots says the requested time is free and the
  model only answers with text, code prepares the book_grooming Pending itself;
- a cancel goal is handled by code without the model: it looks the booking up
  (get_my_bookings) and prepares the cancel_booking Pending (or says honestly why it can't);
- grounding: a booking / slot goal is never answered without check_slots: if the model
  skipped it, code runs it and the reply is built from the result, not the model's text;
  a slot / booking goal answered with text gets its reply built from the latest check_slots
  (free times, or the honest failure), not the model's wording; a book_grooming with a
  slot_id that check_slots never offered is rejected; a view_bookings goal is always answered
  from get_my_bookings; a booking the pet already has (when one was mentioned earlier in this
  chat) is reported, not offered again;
- the loop stops on a repeated identical call or after agent.max_steps steps.
State is saved after every step so a restart can continue.
"""
from __future__ import annotations

import re
from dataclasses import asdict
from uuid import uuid4

from servicemate.agent import templates, workflows
from servicemate.config import CFG
from servicemate.core import state_store
from servicemate.core.models import (Intent, Parsed, Pending, Result, Session, SessionState,
                                     ToolCall)
from servicemate.llm import client
from servicemate.memory import budget, usual
from servicemate.obs import logger
from servicemate.tools import gateway, schemas

WRITE_TOOLS = {"book_grooming", "cancel_booking"}
REF = re.compile(r"\bB\d{4}\b")


def run(parsed: Parsed, state: SessionState, session: Session) -> str:
    """Return the reply after running the loop, or a confirm question when a write is proposed."""
    for intent in parsed.intents:
        if intent.type == "book_usual" and not _apply_usual(intent, state, session):
            if len(parsed.intents) == 1:
                return ("I don't have a usual booking saved for you yet. Which service, "
                        "date and time would you like?")
            continue
        state.goals.append(asdict(intent))

    replies: list[str] = []
    for step in range(CFG["agent"]["max_steps"]):
        # ===== THINK =====
        if _code_cancels(state):                           # cancel: code looks it up (ANSWER)
            resp, call, text = None, None, None
        else:
            messages = budget.build("agent", state, session)
            resp = client.chat(messages, kind="agent", session=session,
                               tools=schemas.for_llm(exclude=state.blocked_tools))
            call, text = resp.tool_call, resp.text
        if call is not None and _repeats_previous(call, state):     # stop rule
            logger.event(session, "react_stop", step=step, reason="repeated_call", tool=call.name)
            _task_done(state)
            return " ".join([*replies, _stopped(state)])
        if call is not None and call.name == "book_grooming" and not _slot_offered(call.args, state):
            logger.event(session, "react_step", step=step, tool=call.name, status="rejected",
                         reason="slot_not_from_check_slots")
            call, text = None, None                        # handled below from real data

        # ===== ANSWER =====
        if call is None:                                   # the model answered a goal
            pending, honest = _cancel_fallback(state, session, step)
            checked = None
            if pending is None and honest is None:
                checked = _check_slots_from_code(state, session, step)
                pending = _booking_fallback(state)
            if pending:                                    # model forgot the write: code prepares it
                state.pending = asdict(pending)
                logger.event(session, "react_step", step=step, tool=pending.tool,
                             status="pending", source="fallback")
                state_store.save(session, state)
                return " ".join([*replies, templates.confirm_question(pending)])
            if honest is None:                             # read goals: answer from real data
                honest = _view_bookings_answer(state, session, step) \
                    or _already_booked_answer(state, session, step)
            if honest:                                     # code-built answer replaces model text
                text = honest
            elif checked is not None or not text or _goal_type(state) in SLOT_GOALS:
                text = _slots_answer(state, checked) or text   # model text is unverified
            logger.event(session, "react_step", step=step, action="answer")
            if text:
                replies.append(text.strip())
            if state.goals:
                state.goals.pop(0)
            if state.goals:
                state_store.save(session, state)
                continue
            done = _stopped(state) if not replies else ""   # empty answer: report real writes
            _task_done(state)
            state_store.save(session, state)
            return " ".join(replies) or done

        # ===== ACT =====
        if call.name in WRITE_TOOLS:                       # pause: ask before any change
            pending = _new_pending(call.name, call.args, state)
            state.pending = asdict(pending)
            logger.event(session, "react_step", step=step, tool=call.name, status="pending")
            state_store.save(session, state)
            return " ".join([*replies, templates.confirm_question(pending)])

        result = gateway.call(call.name, call.args, session, state)   # read tool runs here

        # ===== OBSERVE=====
        state.scratchpad.append({"thought": resp.text or "",
                                 "call": {"name": call.name, "args": call.args,
                                          "call_id": call.call_id or f"call_{step}"},
                                 "result": asdict(result)})
        state.turn_results.append(asdict(result))
        logger.event(session, "react_step", step=step, tool=call.name, status=result.status)
        state_store.save(session, state)

    logger.event(session, "react_stop", step=CFG["agent"]["max_steps"], reason="max_steps")
    _task_done(state)
    return " ".join([*replies, _stopped(state)])


def _stopped(state: SessionState) -> str:
    """Return the honest reply when the loop stops early: report any write done this turn."""
    done = [r for r in state.turn_results if r["tool"] in WRITE_TOOLS and r["status"] == "ok"]
    if done:
        return " ".join(templates.write_done(r) for r in done)
    return templates.nothing_changed()


def _new_pending(tool: str, args: dict, state: SessionState) -> Pending:
    """Return a Pending write with a fresh idempotency key and a customer-readable summary."""
    return Pending(kind="tool", tool=tool, args=args, idem_key=uuid4().hex,
                   summary=templates.describe_write(tool, args, state))


def _booking_fallback(state: SessionState) -> Pending | None:
    """Return a book_grooming Pending when the model answered with text although the
    current goal is a booking and this task's latest check_slots says the requested time
    is free; otherwise None. Nothing is written: the customer still has to say yes.

    Skipped once a book_grooming has run for this task (after the latest check_slots), so a
    confirmed or refused booking is never offered again."""
    goal = state.goals[0] if state.goals else None
    if not goal or goal.get("type") not in ("book", "book_usual"):
        return None
    for step in reversed(state.scratchpad):
        name, args, result = step["call"]["name"], step["call"]["args"], step["result"]
        if name == "book_grooming":
            return None
        if name != "check_slots":
            continue
        if result["status"] != "ok" or not (result.get("data") or {}).get("requested_free"):
            return None
        if not _matches_goal(args, goal, state):
            return None
        slot = next((s for s in result["data"].get("free", []) if s["start"] == args.get("time")),
                    None)
        if slot is None:
            return None
        return _new_pending("book_grooming", {"pet_id": args["pet_id"], "slot_id": slot["slot_id"],
                                              "service": args["service"]}, state)
    return None


def _cancel_fallback(state: SessionState, session: Session,
                     step: int) -> tuple[Pending | None, str | None]:
    """When the model answered a cancel goal with text instead of proposing cancel_booking,
    look the booking up (get_my_bookings from code, unless this task already has it) and return
    (cancel_booking Pending, None) for exactly one match, or (None, honest reply) otherwise.
    Returns (None, None) when not needed: the goal is not a cancel, or cancel_booking already ran.
    Nothing is written: the customer still has to say yes."""
    goal = state.goals[0] if state.goals else None
    if not goal or goal.get("type") != "cancel":
        return None, None
    if any(s["call"]["name"] == "cancel_booking" for s in state.scratchpad):
        return None, None                                  # the write ran: the model's answer stands
    seen = _bookings_from_code(state, session, step)
    if seen["status"] != "ok":
        return None, workflows.not_ok_reply(Result(**seen))
    match = _matching_bookings(seen.get("data") or [], goal)
    if len(match) == 1:
        return _new_pending("cancel_booking", {"booking_ref": match[0]["booking_ref"]}, state), None
    if not match:
        return None, "I couldn't find an upcoming booking that matches, so nothing was cancelled."
    options = "; ".join(f"{b['booking_ref']} ({templates.service_name(b.get('service'))}, "
                        f"{templates.fmt_date(b['date'])})" for b in match)
    return None, f"Which booking would you like to cancel: {options}?"


def _bookings_from_code(state: SessionState, session: Session, step: int) -> dict:
    """Return this task's latest ok get_my_bookings result (as dict); if there is none, run
    get_my_bookings from code, record it like a model step and return its result (any status)."""
    seen = next((s["result"] for s in reversed(state.scratchpad)
                 if s["call"]["name"] == "get_my_bookings" and s["result"]["status"] == "ok"), None)
    if seen is not None:
        return seen
    args = {"status": "upcoming"}
    result = gateway.call("get_my_bookings", args, session, state)
    state.scratchpad.append({"thought": "", "call": {"name": "get_my_bookings", "args": args,
                                                     "call_id": f"code_{step}"},
                             "result": asdict(result)})
    state.turn_results.append(asdict(result))
    logger.event(session, "react_step", step=step, tool="get_my_bookings",
                 status=result.status, source="code")
    return asdict(result)


def _view_bookings_answer(state: SessionState, session: Session, step: int) -> str | None:
    """For a view_bookings goal, return the list built from real get_my_bookings data (the
    model's own text is never used for it); None for other goals."""
    goal = state.goals[0] if state.goals else None
    if not goal or goal.get("type") != "view_bookings":
        return None
    seen = _bookings_from_code(state, session, step)
    if seen["status"] != "ok":
        return workflows.not_ok_reply(Result(**seen))
    return workflows.bookings_text(seen.get("data") or [])


def _already_booked_answer(state: SessionState, session: Session, step: int) -> str | None:
    """For a booking goal whose requested time came back not free, return "<pet> already has
    ... booked" when that pet's own booking is exactly what was asked (same date, time and,
    if given, service); None otherwise. Stops a finished booking being asked for again.

    Only looks bookings up (get_my_bookings) when an earlier reply in this chat named a booking
    ref: a fresh booking request does not need that extra call."""
    goal = state.goals[0] if state.goals else None
    if not goal or goal.get("type") not in ("book", "book_usual"):
        return None
    if not (goal.get("date") and goal.get("time")):
        return None
    if any(s["call"]["name"] == "book_grooming" for s in state.scratchpad):
        return None                                        # this task's booking already ran
    if not _ref_mentioned_before(state):
        return None                                        # no booking talked about: no lookup
    check = next((s for s in reversed(state.scratchpad) if s["call"]["name"] == "check_slots"
                  and _matches_goal(s["call"]["args"], goal, state)), None)
    if check is None or check["result"]["status"] != "ok" \
            or (check["result"].get("data") or {}).get("requested_free"):
        return None
    seen = _bookings_from_code(state, session, step)
    if seen["status"] != "ok":
        return None
    for b in seen.get("data") or []:
        if b.get("status") == "cancelled" or b.get("date") != goal["date"] \
                or b.get("start") != goal["time"]:
            continue
        if goal.get("pet") and (b.get("pet") or "").casefold() != goal["pet"].casefold():
            continue
        if goal.get("service") and b.get("service") != goal["service"]:
            continue
        return (f"{b['pet']} already has a {templates.service_name(b['service'])} booked on "
                f"{templates.fmt_date(b['date'])} at {templates.fmt_time(b['start'])} with "
                f"{b['groomer']} ({b['booking_ref']}).")
    return None


def _matching_bookings(bookings: list[dict], goal: dict) -> list[dict]:
    """Return the not-cancelled bookings that fit the cancel goal: by ref if given, else by
    date and pet; the service only narrows the list when more than one is left."""
    live = [b for b in bookings if b.get("status") != "cancelled"]
    if goal.get("booking_ref"):
        return [b for b in live if b["booking_ref"] == goal["booking_ref"]]
    if goal.get("date"):
        live = [b for b in live if b.get("date") == goal["date"]]
    if goal.get("pet"):
        live = [b for b in live if (b.get("pet") or "").casefold() == goal["pet"].casefold()]
    if len(live) > 1 and goal.get("service"):
        same = [b for b in live if b.get("service") == goal["service"]]
        live = same or live
    return live


SLOT_GOALS = {"book", "book_usual", "check_slots"}


def _check_slots_from_code(state: SessionState, session: Session, step: int) -> Result | None:
    """Run check_slots from code with the goal's exact details (date, service, pet, time) when
    the model answered a booking / slot goal without such a check in this task: it never
    checked, checked another date, or left out the customer's time. Returns the Result, or
    None if not needed (already checked / already booked) or not possible (details missing)."""
    goal = state.goals[0] if state.goals else None
    if not goal or goal.get("type") not in SLOT_GOALS:
        return None
    if not (goal.get("service") and goal.get("date")):
        return None
    cached = _cached_pet_id(goal, state)
    if any(s["call"]["name"] == "book_grooming"
           and (cached is None or s["call"]["args"].get("pet_id") == cached)
           for s in state.scratchpad):
        return None                                        # this pet's booking already ran
    if any(s["call"]["name"] == "check_slots" and _matches_goal(s["call"]["args"], goal, state)
           for s in state.scratchpad):
        return None                                        # the right check already exists
    pet_id = cached or workflows.find_pet_id(goal.get("pet"), state, session)
    if not isinstance(pet_id, str):
        return None
    args = {"date": goal["date"], "service": goal["service"], "pet_id": pet_id}
    if goal.get("time"):
        args["time"] = goal["time"]
    result = gateway.call("check_slots", args, session, state)
    state.scratchpad.append({"thought": "", "call": {"name": "check_slots", "args": args,
                                                     "call_id": f"code_{step}"},
                             "result": asdict(result)})
    state.turn_results.append(asdict(result))
    logger.event(session, "react_step", step=step, tool="check_slots", status=result.status,
                 source="code")
    return result


def _cached_pet_id(goal: dict, state: SessionState) -> str | None:
    """Return the goal pet's id from the cached pet list (no tool call), or None if unknown."""
    pets = state.slots.get("pets") or []
    if not goal.get("pet"):
        return pets[0]["pet_id"] if len(pets) == 1 else None
    return next((p["pet_id"] for p in pets if p["name"].casefold() == goal["pet"].casefold()),
                None)


def _slots_answer(state: SessionState, checked: Result | None) -> str | None:
    """Return a reply built from this task's latest check_slots result (free times, or the
    honest reply when that check failed), or None if there is none."""
    if checked is not None and checked.status != "ok":
        return workflows.not_ok_reply(checked)
    for step in reversed(state.scratchpad):
        if step["call"]["name"] != "check_slots":
            continue
        if step["result"]["status"] != "ok":
            return workflows.not_ok_reply(Result(**step["result"]))
        args = step["call"]["args"]
        return templates.slots_text(args["service"], args["date"], args.get("time"),
                                    step["result"]["data"])
    return None


def _slot_offered(args: dict, state: SessionState) -> bool:
    """Return True if the slot_id was returned as free by a check_slots in this task."""
    return any(step["call"]["name"] == "check_slots" and step["result"]["status"] == "ok"
               and any(s["slot_id"] == args.get("slot_id")
                       for s in (step["result"].get("data") or {}).get("free", []))
               for step in state.scratchpad)


def _matches_goal(args: dict, goal: dict, state: SessionState) -> bool:
    """Return True if the checked date, time, service and pet are the ones the goal asks for."""
    for key in ("date", "time", "service"):             # a missing time counts as different
        if goal.get(key) and args.get(key) != goal[key]:
            return False
    if not args.get("pet_id"):
        return False
    pets = state.slots.get("pets") or []
    pet_id = next((p["pet_id"] for p in pets
                   if goal.get("pet") and p["name"].casefold() == goal["pet"].casefold()), None)
    return pet_id is None or pet_id == args["pet_id"]


def _repeats_previous(call: ToolCall, state: SessionState) -> bool:
    """Return True if the call has the same name and args as the last tool call."""
    if not state.scratchpad:
        return False
    last = state.scratchpad[-1]["call"]
    return last["name"] == call.name and last["args"] == call.args


def _apply_usual(intent: Intent, state: SessionState, session: Session) -> bool:
    """Fill the intent and state.slots from the customer's usual booking. Returns False if none."""
    found = usual.usual_booking(session.customer_id)
    if not found:
        return False
    for key in ("pet", "service"):
        if getattr(intent, key) is None and found.get(key):
            setattr(intent, key, found[key])
    if intent.time is None and found.get("time_pref"):
        intent.time = found["time_pref"]
    for key, value in found.items():
        if value is not None:
            state.slots.setdefault(key, value)
    return True


def _goal_type(state: SessionState) -> str | None:
    """Return the type of the goal being worked on, or None."""
    return state.goals[0].get("type") if state.goals else None


def _code_cancels(state: SessionState) -> bool:
    """Return True when the current goal is a cancel that code should look up now (no model
    step needed): no cancel_booking has run for this task yet."""
    return _goal_type(state) == "cancel" and not any(
        s["call"]["name"] == "cancel_booking" for s in state.scratchpad)


def _ref_mentioned_before(state: SessionState) -> bool:
    """Return True if an earlier assistant reply in this chat named a booking ref (B1234)."""
    return any(m.get("role") == "assistant" and REF.search(str(m.get("content") or ""))
               for m in state.history)


def _task_done(state: SessionState) -> None:
    """Forget the finished (or abandoned) task: goals and scratchpad."""
    state.goals = []
    state.scratchpad = []
