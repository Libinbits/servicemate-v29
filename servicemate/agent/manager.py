"""Runs one customer turn end to end (AGENTS.md section 4).

load -> pending yes/no -> parse -> missing details -> route -> act -> guard -> finish
"""
from __future__ import annotations

from servicemate.agent import baseline, confirm, guard, react, router, templates, workflows
from servicemate.config import CFG
from servicemate.core import state_store
from servicemate.core.models import Parsed, Session, SessionState
from servicemate.memory import handler, long_term, short_term
from servicemate.nlu import parse
from servicemate.obs import logger

SLOT_FIELDS = ("pet", "service", "date", "time", "booking_ref")
KEEP_SLOTS = {"pets"}          # cached lookups that outlive one task
TASK_PATHS = {"workflow", "react", "confirm"}   # paths that finish (or drop) a task


def handle_turn(session: Session, state: SessionState, text: str) -> str:
    """Return the reply to one customer message. State is saved after every step."""
    text = (text or "").strip()
    state.turn += 1
    state.turn_results = []
    logger.set_turn(state.turn)

    if state.pending:                                     # step 2: answer to a confirmation
        reply = confirm.handle(state, text, session)
        state_store.save(session, state)
        if reply is not None:
            return _finish(session, state, text, reply, path="confirm")

    parsed = parse.parse(text, state, session)            # step 3
    if parsed.fallback_question:
        return _finish(session, state, text, parsed.fallback_question, path="fallback")
    if not parsed.intents:
        return _finish(session, state, text, templates.fallback(), path="fallback")

    _remember_slots(state, parsed)                        # step 4
    if parsed.missing:
        return _finish(session, state, text, templates.ask_for(parsed.missing), path="ask")

    path = router.route(parsed)                           # step 5
    logger.event(session, "route", path=path, intents=[i.type for i in parsed.intents])
    reply = _act(path, parsed, state, session)            # step 6
    state_store.save(session, state)
    return _finish(session, state, text, reply, path=path)


def _remember_slots(state: SessionState, parsed: Parsed) -> None:
    """Keep the details given so far in state.slots (first intent wins per field)."""
    for intent in parsed.intents:
        for name in SLOT_FIELDS:
            value = getattr(intent, name)
            if value is not None and name not in state.slots:
                state.slots[name] = value


def _act(path: str, parsed: Parsed, state: SessionState, session: Session) -> str:
    """Run the chosen path and return its reply."""
    if path == "refuse":
        return templates.out_of_scope()
    dropped = any(i.type == "out_of_scope" for i in parsed.intents)
    parsed = Parsed([i for i in parsed.intents if i.type != "out_of_scope"],
                    parsed.missing, parsed.fallback_question)
    if path == "memory":
        reply = handler.handle(parsed, state, session)
    elif path == "workflow":
        reply = workflows.run(parsed, state, session)
    elif CFG["agent"].get("mode") == "baseline":
        reply = baseline.run(parsed, state, session)
    else:
        reply = react.run(parsed, state, session)
    return f"{reply} {templates.out_of_scope_part()}" if dropped else reply


def _finish(session: Session, state: SessionState, text: str, reply: str, path: str) -> str:
    """Guard the reply, update memory, maybe offer to remember, save, log. Returns the reply."""
    reply = guard.check(reply, state, session)            # step 7
    if path in TASK_PATHS and state.pending is None and not state.goals:   # task over
        state.slots = {k: v for k, v in state.slots.items() if k in KEEP_SLOTS}
    short_term.add_turn(state, text, reply)               # step 8
    if state.pending is None:
        question = long_term.offer_new_facts(state, session)   # D sets state.pending
        if question:
            reply = f"{reply} {question}"
            if state.history and state.history[-1].get("role") == "assistant":
                state.history[-1]["content"] = reply
    state_store.save(session, state)
    logger.event(session, "turn", path=path, user=text, reply=reply,
                 pending=(state.pending or {}).get("tool") or (state.pending or {}).get("kind"),
                 results=[{"tool": r["tool"], "status": r["status"]} for r in state.turn_results])
    return reply

