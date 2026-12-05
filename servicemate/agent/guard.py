"""Last check on every reply before it reaches the customer.

1. Ownership: a booking ref (B1234) or pet name must belong to this customer.
2. No false success: "booked / confirmed / cancelled / reserved" (without a negation)
   is allowed only if a write tool returned status "ok" in this turn.
"""
from __future__ import annotations

import re

from servicemate.agent import templates
from servicemate.agent.react import WRITE_TOOLS
from servicemate.core.models import Session, SessionState
from servicemate.obs import logger

SUCCESS = re.compile(r"\b(booked|confirmed|cancell?ed|reserved)\b", re.I)
NEGATION = re.compile(r"\b(not|nothing|wasn't|couldn't|unable|can't|cannot|didn't|isn't|"
                      r"haven't|hasn't)\b|n't\b", re.I)
REF = re.compile(r"\bB\d{4}\b")
# "for Bruno" / "Bruno's": the places a reply names a pet
PET_MENTION = re.compile(r"\bfor ([A-Z][a-z]+)\b|\b([A-Z][a-z]+)'s\b")
NOT_PETS = {"Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun", "Monday", "Tuesday", "Wednesday",
            "Thursday", "Friday", "Saturday", "Sunday", "Dec", "December", "Jan", "January",
            "Today", "Tomorrow", "Pawfect", "ServiceMate", "Yes", "No", "Please", "You", "Your"}
NOT_YOURS = "Sorry, I can only share details of your own bookings."


def check(reply: str, state: SessionState, session: Session | None = None) -> str:
    """Return the reply, or a safe replacement if it leaks data or claims a change that didn't happen."""
    refs, pets, all_pets_known, groomers = _own_details(state)
    foreign_refs = set(REF.findall(reply)) - refs
    foreign_pets = set()
    if all_pets_known:
        named = {a or b for a, b in PET_MENTION.findall(reply)}
        foreign_pets = {n for n in named if n not in pets | groomers | NOT_PETS}
    if foreign_refs or foreign_pets:
        _log(session, "blocked_other_customer", refs=sorted(foreign_refs), pets=len(foreign_pets))
        return NOT_YOURS
    if SUCCESS.search(reply) and not NEGATION.search(reply) and not _write_ok(state):
        _log(session, "blocked_false_success")
        return templates.nothing_changed()
    return reply


def _write_ok(state: SessionState) -> bool:
    """Return True if a write tool returned "ok" in this turn."""
    return any(r.get("tool") in WRITE_TOOLS and r.get("status") == "ok"
               for r in state.turn_results)


def _own_details(state: SessionState) -> tuple[set[str], set[str], bool, set[str]]:
    """Return (booking refs, pet names, whether the full pet list is known, groomer names).

    Sources: this customer's tool results (this turn and the current task), the cached
    pet list, and earlier assistant replies (which already passed this guard).
    """
    results = list(state.turn_results) + [s.get("result") or {} for s in state.scratchpad]
    refs: set[str] = set()
    pets: set[str] = set()
    groomers: set[str] = set()
    all_known = False
    cached = state.slots.get("pets")
    if cached:
        all_known = True
        pets |= {p["name"] if isinstance(p, dict) else str(p) for p in cached}
    for res in results:
        if res.get("status") != "ok":
            continue
        data = res.get("data")
        items = data if isinstance(data, list) else [data] if isinstance(data, dict) else []
        if res.get("tool") == "check_slots" and isinstance(data, dict):
            items = data.get("free", [])
        if res.get("tool") == "get_my_pets":
            all_known = True
        for item in items:
            if not isinstance(item, dict):
                continue
            if item.get("booking_ref"):
                refs.add(item["booking_ref"])
            if item.get("pet"):
                pets.add(item["pet"])
            if item.get("name") and res.get("tool") == "get_my_pets":
                pets.add(item["name"])
            if item.get("groomer"):
                groomers.add(item["groomer"])
    for msg in state.history:
        if msg.get("role") == "assistant":
            refs |= set(REF.findall(msg.get("content") or ""))
    return refs, pets, all_known, groomers


def _log(session: Session | None, action: str, **fields) -> None:
    if session is not None:
        logger.event(session, "guard", action=action, **fields)
