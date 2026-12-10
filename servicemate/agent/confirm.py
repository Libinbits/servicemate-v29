"""Yes/no handling for a saved Pending action (step 2 of the turn flow).

A write runs only here, from the saved Pending, with its saved idempotency key.
"""
from __future__ import annotations

import re
from dataclasses import asdict

from servicemate.agent import baseline, react, templates
from servicemate.config import CFG
from servicemate.core import state_store
from servicemate.core.models import Parsed, Pending, Session, SessionState
from servicemate.memory import long_term
from servicemate.obs import logger
from servicemate.tools import gateway

YES_PHRASES = {"yes", "y", "yeah", "yep", "yup", "sure", "ok", "okay", "confirm", "confirmed",
               "go ahead", "please do", "do it", "correct", "that's right", "sounds good",
               "yes please", "yes go ahead", "yes do it", "ok go ahead", "absolutely",
               "of course", "book it", "please", "great"}
NO_PHRASES = {"no", "n", "nope", "nah", "no thanks", "no thank you", "don't", "do not",
              "dont", "stop", "never mind", "nevermind", "not now", "leave it", "skip"}
_FILLER = {"please", "thanks", "thank", "you", "it", "that", "go", "ahead", "do", "sure"}


def yes_no(text: str) -> str | None:
    """Return "yes", "no", or None when the message is neither a clear yes nor a clear no."""
    words = re.findall(r"[a-z']+", (text or "").lower())
    if not words or re.search(r"\d", text or ""):
        return None
    phrase = " ".join(words)
    if phrase in YES_PHRASES:
        return "yes"
    if phrase in NO_PHRASES:
        return "no"
    rest_is_filler = all(w in _FILLER for w in words[1:])
    if words[0] in {"yes", "yeah", "yep", "ok", "okay", "sure"} and rest_is_filler:
        return "yes"
    if words[0] in {"no", "nope", "nah"} and rest_is_filler:
        return "no"
    return None


def handle(state: SessionState, text: str, session: Session) -> str | None:
    """Answer a pending confirmation. Returns the reply, or None if `text` is not yes/no.

    None means the pending action was dropped and the message is handled as a new one.
    After a write the reply is built by code from its Result: what was booked / cancelled
    (then the loop goes on with the next goal, if any) or why it failed (the task ends).
    """
    pending = Pending(**state.pending)
    answer = yes_no(text)
    logger.event(session, "confirm", answer=answer or "other", kind=pending.kind,
                 tool=pending.tool)
    if answer in (None, "no"):                 # drop the action and the task it belonged to
        state.pending = None
        state.goals, state.scratchpad = [], []
        return None if answer is None else templates.nothing_changed()
    if pending.kind == "save_memory":
        long_term.save(session.customer_id, pending.facts or [], session)
        state.pending = None
        return templates.remembered()
    result = gateway.call(pending.tool, pending.args or {}, session, state,
                          idem_key=pending.idem_key)
    step = {"call": {"name": pending.tool, "args": pending.args or {}, "call_id": "confirmed"},
            "result": asdict(result)}
    state.scratchpad.append(step)
    state.turn_results.append(asdict(result))
    state.pending = None        # cleared only after the write ran (same key on any retry)
    state_store.save(session, state)
    if CFG["agent"].get("mode") == "baseline":
        return baseline.after_write(state)
    if result.status != "ok":   # refused / system failure: honest reply from code, task ends
        state.goals, state.scratchpad = [], []
        state_store.save(session, state)
        return templates.write_failed(asdict(result))
    done = templates.write_done(asdict(result))       # the reply states only what really ran
    if state.goals:
        state.goals.pop(0)                             # this write finished the current goal
    if not state.goals:
        state.scratchpad = []
        state_store.save(session, state)
        return done
    return f"{done} {react.run(Parsed([]), state, session)}"   # next goal of a multi-ask

