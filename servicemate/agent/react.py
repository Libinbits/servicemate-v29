"""Our own ReAct loop: think -> tool -> observe, one LLM call per step.

The LLM only proposes a tool call; this module decides what happens:
- read tools run through the gateway and the observation goes into state.scratchpad;
- write tools are never run here: they are saved as a Pending and the customer is asked
  to confirm (agent/confirm.py runs them after a yes);
- the loop stops on a repeated identical call or after agent.max_steps steps.
State is saved after every step so a restart can continue.
"""
from __future__ import annotations

from dataclasses import asdict
from uuid import uuid4

from servicemate.agent import templates
from servicemate.config import CFG
from servicemate.core import state_store
from servicemate.core.models import Intent, Parsed, Pending, Session, SessionState, ToolCall
from servicemate.llm import client
from servicemate.memory import budget, usual
from servicemate.obs import logger
from servicemate.tools import gateway, schemas

WRITE_TOOLS = {"book_grooming", "cancel_booking"}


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
        messages = budget.build("agent", state, session)
        resp = client.chat(messages, kind="agent", session=session,
                           tools=schemas.for_llm(exclude=state.blocked_tools))
        call = resp.tool_call

        if call is None:                                   # the model answered a goal
            logger.event(session, "react_step", step=step, action="answer")
            if resp.text:
                replies.append(resp.text.strip())
            if state.goals:
                state.goals.pop(0)
            if state.goals:
                state_store.save(session, state)
                continue
            _task_done(state)
            state_store.save(session, state)
            return " ".join(replies) or templates.nothing_changed()

        if _repeats_previous(call, state):                 # stop rule
            logger.event(session, "react_stop", step=step, reason="repeated_call", tool=call.name)
            _task_done(state)
            return " ".join([*replies, _stopped(state)])

        if call.name in WRITE_TOOLS:                       # pause: ask before any change
            pending = Pending(kind="tool", tool=call.name, args=call.args,
                              idem_key=uuid4().hex,
                              summary=templates.describe_write(call.name, call.args, state))
            state.pending = asdict(pending)
            logger.event(session, "react_step", step=step, tool=call.name, status="pending")
            state_store.save(session, state)
            return " ".join([*replies, templates.confirm_question(pending)])

        result = gateway.call(call.name, call.args, session, state)   # act + observe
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


def _task_done(state: SessionState) -> None:
    """Forget the finished (or abandoned) task: goals and scratchpad."""
    state.goals = []
    state.scratchpad = []
