"""Tests for the agent core (owner A): router, confirmation, ReAct loop, guard, restart,
baseline, config and CLI helpers. LLM answers are scripted (see conftest.scripted_llm)."""
from __future__ import annotations

import importlib
import pkgutil
import re
from dataclasses import asdict
from pathlib import Path

import pytest
import yaml

import servicemate
from servicemate import cli
from servicemate.agent import baseline, confirm, guard, manager, react, router, templates
from servicemate.config import CFG, apply_overrides, config_hash
from servicemate.core import state_store
from servicemate.core.models import Intent, Parsed, Pending, Result, Session, SessionState, ToolCall
from servicemate.tools import catalog, gateway
from tests.conftest import parse_answer

BOOK = {"type": "book", "pet": "Bruno", "service": "full_groom", "date": "2026-12-21",
        "time": "10:00"}
CHECK = ToolCall("check_slots", {"date": "2026-12-21", "service": "full_groom",
                                 "pet_id": "P001", "time": "10:00"}, "c1")
SLOT = "SL-2026-12-21-1400-Anu"
BOOK_CALL = ToolCall("book_grooming", {"pet_id": "P001", "slot_id": SLOT,
                                       "service": "full_groom"}, "c2")
DONE = "Done! Bruno's full groom is booked for Mon 21 Dec at 2:00 pm."   # no ref: B's DB assigns it
REF = re.compile(r"\bB\d{4}\b")


def parsed(*types: str, **fields) -> Parsed:
    return Parsed([Intent(t, **fields) for t in types])


def booked_ref(state: SessionState) -> str:
    """Return the booking_ref the real book_grooming returned in this turn."""
    return next(r["data"]["booking_ref"] for r in state.turn_results
                if r["tool"] == "book_grooming" and r["status"] == "ok")


@pytest.fixture(autouse=True)
def no_random_faults():
    """Agent tests check agent logic: switch off B's random tool faults and retry waits.
    Fault handling itself is tested in B's test_gateway.py (CFG is restored by conftest)."""
    CFG["reliability"].update(fault_rate=0.0, retry_waits_s=[0, 0], fail_after_commit=False)
    gateway.reset_faults()
    yield
    gateway.reset_faults()


@pytest.fixture
def gateway_spy(monkeypatch):
    """Record every gateway call as (tool, args, idem_key) and pass it through."""
    real, calls = gateway.call, []

    def spy(tool, args, session, state, idem_key=None):
        calls.append((tool, args, idem_key))
        return real(tool, args, session, state, idem_key=idem_key)

    monkeypatch.setattr(gateway, "call", spy)
    return calls


def test_every_module_imports():
    for mod in pkgutil.walk_packages(servicemate.__path__, "servicemate."):
        importlib.import_module(mod.name)


# --- router -------------------------------------------------------------------------------

@pytest.mark.parametrize("types, path", [
    (["out_of_scope"], "refuse"),
    (["forget"], "memory"),
    (["save_preference", "recall_memory"], "memory"),
    (["faq"], "workflow"),
    (["view_bookings"], "workflow"),
    (["check_slots"], "workflow"),
    (["faq", "out_of_scope"], "workflow"),
    (["book"], "react"),
    (["cancel"], "react"),
    (["book_usual"], "react"),
    (["faq", "view_bookings"], "react"),
    (["forget", "book"], "react"),
])
def test_router_paths(types, path):
    assert router.route(parsed(*types)) == path


def test_router_fast_path_off_sends_reads_to_react():
    CFG["agent"]["fast_path"] = False
    assert router.route(parsed("faq")) == "react"


# --- confirmation ---------------------------------------------------------------------------

@pytest.mark.parametrize("text, answer", [
    ("yes", "yes"), ("Yes please!", "yes"), ("ok go ahead", "yes"), ("sure", "yes"),
    ("no", "no"), ("No thanks.", "no"), ("nope", "no"),
    ("no, 4 pm instead", None), ("yes but at 3pm", None), ("cancel B1001", None),
    ("what are your hours", None), ("", None),
])
def test_yes_no(text, answer):
    assert confirm.yes_no(text) == answer


def _pending_booking(state: SessionState, key: str = "key-123") -> None:
    state.goals = [BOOK]
    state.pending = asdict(Pending(kind="tool", tool="book_grooming", args=BOOK_CALL.args,
                                   idem_key=key, summary="full groom for Bruno"))


def test_confirm_yes_runs_saved_write_with_saved_key(session, state, scripted_llm, gateway_spy):
    _pending_booking(state)
    scripted_llm(agent=[DONE])
    reply = confirm.handle(state, "yes", session)
    assert gateway_spy == [("book_grooming", BOOK_CALL.args, "key-123")]
    assert state.pending is None and "booked" in reply
    assert state.turn_results[-1]["status"] == "ok"


def test_confirm_no_changes_nothing(session, state, gateway_spy):
    _pending_booking(state)
    assert confirm.handle(state, "no", session) == templates.nothing_changed()
    assert state.pending is None and gateway_spy == []


def test_confirm_topic_change_drops_pending_and_handles_new_message(
        session, state, scripted_llm, gateway_spy, read_log):
    _pending_booking(state)
    scripted_llm(parse=[parse_answer({"type": "view_bookings"})])
    reply = manager.handle_turn(session, state, "actually, show my bookings")
    assert state.pending is None
    assert [c[0] for c in gateway_spy] == ["get_my_bookings"]
    assert "B1001" in reply
    assert any(l["event"] == "route" and l["path"] == "workflow" for l in read_log())


def test_save_memory_yes_saves_fact(session, state, monkeypatch):
    saved = []
    monkeypatch.setattr(confirm.long_term, "save", lambda cid, facts, s: saved.append(facts))
    state.pending = asdict(Pending(kind="save_memory", facts=[{"key": "groomer_pref",
                                                               "value": "Anu"}]))
    assert confirm.handle(state, "yes", session) == templates.remembered()
    assert saved == [[{"key": "groomer_pref", "value": "Anu"}]]


# --- ReAct loop -------------------------------------------------------------------------------

def test_loop_pauses_on_write(session, state, scripted_llm, gateway_spy):
    scripted_llm(agent=[CHECK, BOOK_CALL])
    reply = react.run(Parsed([Intent(**BOOK)]), state, session)
    assert reply.startswith("Please confirm:") and "Mon 21 Dec" in reply
    assert [c[0] for c in gateway_spy] == ["check_slots"]          # write NOT run
    assert state.pending["tool"] == "book_grooming" and state.pending["idem_key"]
    saved = SessionState.from_dict(__import__("json").loads(
        state_store.latest_for("C001")["state_json"]))
    assert saved.pending == state.pending                            # saved before returning


def test_loop_stops_on_identical_call(session, state, scripted_llm, gateway_spy, read_log):
    scripted_llm(agent=[CHECK, CHECK])
    reply = react.run(Parsed([Intent(**BOOK)]), state, session)
    assert reply == templates.nothing_changed()
    assert len(gateway_spy) == 1 and state.goals == [] and state.scratchpad == []
    assert any(l["event"] == "react_stop" and l["reason"] == "repeated_call" for l in read_log())


def test_loop_stops_at_max_steps(session, state, scripted_llm, gateway_spy):
    CFG["agent"]["max_steps"] = 3
    scripted_llm(agent=[ToolCall("get_faq", {"query": f"q{i}"}) for i in range(5)])
    reply = react.run(parsed("faq", query="q"), state, session)
    assert reply == templates.nothing_changed() and len(gateway_spy) == 3


def test_loop_hides_blocked_tools(session, state, scripted_llm):
    state.blocked_tools = ["check_slots"]
    llm = scripted_llm(agent=["Sorry, I can't check slots right now."])
    react.run(Parsed([Intent(**BOOK)]), state, session)
    assert "check_slots" not in llm.calls[0][1] and "book_grooming" in llm.calls[0][1]


def test_loop_queues_goals_and_pauses_on_second(session, state, scripted_llm):
    scripted_llm(agent=[ToolCall("get_my_bookings", {}), "You have a bath on Fri 4 Dec.",
                        ToolCall("cancel_booking", {"booking_ref": "B1001"})])
    reply = react.run(Parsed([Intent("view_bookings"), Intent("cancel", booking_ref="B1001")]),
                      state, session)
    assert reply.startswith("Your upcoming bookings:\n- B1001") and "You have a bath" not in reply
    assert "Please confirm: cancel the bath" in reply                 # view answered from real data
    assert [g["type"] for g in state.goals] == ["cancel"]


def test_early_stop_after_real_write_reports_it(session, state, scripted_llm):
    _pending_booking(state)
    scripted_llm(agent=[BOOK_CALL])          # model repeats the write after it ran
    state.scratchpad = []
    reply = confirm.handle(state, "yes", session)
    assert "is booked" in reply and booked_ref(state) in reply


# --- booking fallback: the model found a free slot but answered with text --------------------

BOOK_11 = Intent("book", pet="Bruno", service="full_groom", date="2026-12-21", time="11:00")
CHECK_11 = ToolCall("check_slots", {"date": "2026-12-21", "service": "full_groom",
                                    "pet_id": "P001", "time": "11:00"}, "c11")
SLOT_11 = "SL-2026-12-21-1100-Ravi"     # free in B's seed


def test_fallback_prepares_booking_when_model_only_answers(session, state, scripted_llm, read_log):
    scripted_llm(agent=[CHECK_11, "Here are some free slots: 11:00 am, 11:30 am. Which one?"])
    reply = react.run(Parsed([BOOK_11]), state, session)
    assert reply.startswith("Please confirm:") and "Which one?" not in reply
    assert state.pending["tool"] == "book_grooming"
    assert state.pending["args"] == {"pet_id": "P001", "slot_id": SLOT_11, "service": "full_groom"}
    assert any(l["event"] == "react_step" and l.get("source") == "fallback" for l in read_log())


def test_fallback_not_used_when_requested_time_is_taken(session, state, scripted_llm):
    scripted_llm(agent=[CHECK, "10:00 is taken. Free: 11:00 am, 11:30 am."])   # 10:00 taken
    reply = react.run(Parsed([Intent("book", pet="Bruno", service="full_groom",
                                     date="2026-12-21", time="10:00")]), state, session)
    assert reply.startswith("Sorry, 10:00 am isn't free.") and state.pending is None
    assert "11:00 am (Ravi)" in reply                    # free times come from check_slots


def test_fallback_not_used_for_other_goals(session, state, scripted_llm):
    scripted_llm(agent=[CHECK_11, "Yes, 11:00 am is free."])
    reply = react.run(Parsed([Intent("check_slots", service="full_groom", date="2026-12-21",
                                     time="11:00")]), state, session)
    assert reply.startswith("Yes, 11:00 am is free. Free slots") and state.pending is None


def test_fallback_not_offered_again_after_booking_ran(session, state, scripted_llm):
    scripted_llm(agent=[CHECK_11, "Free slots: 11:00 am. Want it?"])
    react.run(Parsed([BOOK_11]), state, session)
    reply = confirm.handle(state, "yes", session)           # write runs: reply built by code
    assert state.pending is None and reply.startswith("Your full groom for Bruno is booked")
    assert not state.goals and not state.scratchpad       # task finished, nothing offered again
    assert [r["tool"] for r in state.turn_results if r["status"] == "ok"][-1] == "book_grooming"


# --- grounding: no booking answer without real slot data --------------------------------------

def test_code_checks_slots_when_model_answers_from_memory(session, state, scripted_llm):
    scripted_llm(agent=["We have 12:00 PM with Groomer Ravi (60 minutes)."])   # invented
    reply = react.run(Parsed([Intent("book", pet="Bruno", service="full_groom", date="2026-12-21",
                                     time="10:00")]), state, session)        # 10:00 is taken
    assert "60 minutes" not in reply and "10:00 am isn't free" in reply and "11:00 am" in reply
    tools = [r["tool"] for r in state.turn_results]          # no extra bookings lookup
    assert "check_slots" in tools and "get_my_bookings" not in tools and state.pending is None


def test_view_bookings_goal_is_answered_from_real_bookings(session, state, scripted_llm):
    scripted_llm(agent=["Sorry, 11:00 am isn't free. Free slots: 11:30 am."])   # model's off-topic text
    reply = react.run(Parsed([Intent("view_bookings")]), state, session)
    assert reply.startswith("Your upcoming bookings:") and "B1001" in reply
    assert "isn't free" not in reply


def test_booking_the_pet_already_has_is_reported_not_offered(session, state, scripted_llm):
    scripted_llm(agent=["That time is taken, try 11:30 am."])
    state.history = [{"role": "assistant", "content": "Your bath for Bruno is booked (B1001)."}]
    reply = react.run(Parsed([Intent("book", pet="Bruno", service="bath", date="2026-12-04",
                                     time="11:00")]), state, session)   # B1001 in B's seed
    assert reply == "Bruno already has a bath booked on Fri 4 Dec at 11:00 am with Ravi (B1001)."
    assert state.pending is None


def test_code_check_then_fallback_asks_to_confirm_free_time(session, state, scripted_llm):
    scripted_llm(agent=["Sure, booking that now!"])
    reply = react.run(Parsed([BOOK_11]), state, session)
    assert reply.startswith("Please confirm:") and state.pending["args"]["slot_id"] == SLOT_11


def test_invented_slot_id_is_rejected(session, state, scripted_llm, read_log):
    fake = ToolCall("book_grooming", {"pet_id": "P001", "slot_id": "SL-2026-12-21-1600-Anu",
                                      "service": "full_groom"}, "x")
    scripted_llm(agent=[CHECK, fake])                       # 10:00 taken, model invents a slot
    reply = react.run(Parsed([Intent("book", pet="Bruno", service="full_groom",
                                     date="2026-12-21", time="10:00")]), state, session)
    assert state.pending is None and "isn't free" in reply
    assert any(l.get("status") == "rejected" for l in read_log() if l["event"] == "react_step")


def test_code_rechecks_with_customers_time_when_model_left_it_out(session, state, scripted_llm):
    no_time = ToolCall("check_slots", {"date": "2026-12-21", "service": "full_groom",
                                       "pet_id": "P001"}, "nt")
    fake = ToolCall("book_grooming", {"pet_id": "P001", "slot_id": "SL-2026-12-21-1600-Anu",
                                      "service": "full_groom"}, "x")
    scripted_llm(agent=[no_time, fake])                     # no time, then an invented slot
    reply = react.run(Parsed([BOOK_11]), state, session)    # customer asked for 11:00 (free)
    assert reply.startswith("Please confirm:") and state.pending["args"]["slot_id"] == SLOT_11
    checks = [s["call"]["args"] for s in state.scratchpad if s["call"]["name"] == "check_slots"]
    assert checks[-1]["time"] == "11:00"


CANCEL_FRI = Intent("cancel", pet="Bruno", service="bath", date="2026-12-04")   # B1001 in seed
CHECK_NAIL = ToolCall("check_slots", {"date": "2026-12-06", "service": "nail_trim",
                                      "pet_id": "P001", "time": "16:00"}, "cn")


def test_cancel_fallback_when_model_answers_cancel_with_slots(session, state, scripted_llm,
                                                              read_log):
    scripted_llm(agent=[CHECK_NAIL, "Free nail trim slots on Sunday: 4:00 pm."])
    reply = react.run(Parsed([CANCEL_FRI, Intent("book", pet="Bruno", service="nail_trim",
                                                 date="2026-12-06", time="16:00")]),
                      state, session)
    assert reply.startswith("Please confirm: cancel") and "Free nail trim" not in reply
    assert state.pending["tool"] == "cancel_booking"
    assert state.pending["args"] == {"booking_ref": "B1001"}
    assert [g["type"] for g in state.goals] == ["cancel", "book"]     # booking still to do
    assert any(l.get("tool") == "get_my_bookings" and l.get("source") == "code"
               for l in read_log() if l["event"] == "react_step")


def test_cancel_fallback_not_used_after_cancel_ran(session, state, scripted_llm):
    llm = scripted_llm(agent=["Sure, I can help with that."])
    react.run(Parsed([CANCEL_FRI]), state, session)            # code looks the booking up
    reply = confirm.handle(state, "yes", session)             # cancel runs: reply from code
    assert reply == "Booking B1001 is cancelled." and state.pending is None
    assert llm.calls == []                                     # no model step for a cancel
    assert [r["tool"] for r in state.turn_results if r["status"] == "ok"][-1] == "cancel_booking"


def test_cancel_fallback_says_so_when_no_booking_matches(session, state, scripted_llm):
    scripted_llm(agent=["It's cancelled!"])
    reply = react.run(Parsed([Intent("cancel", pet="Bruno", date="2026-12-05")]), state, session)
    assert state.pending is None and "couldn't find" in reply


def test_bare_yes_with_nothing_pending(session, state, scripted_llm):
    scripted_llm(parse=[parse_answer({"type": "out_of_scope"})])
    assert manager.handle_turn(session, state, "yes") == templates.nothing_pending()


def test_answer_to_missing_detail_keeps_each_asks_dates(session, state, scripted_llm):
    first = parse_answer({"type": "cancel", "date": "2026-12-04"},
                         {"type": "book", "service": "nail_trim", "date": "2026-12-06",
                          "time": "16:00"}, missing=["pet"])
    wrong = parse_answer({"type": "cancel", "pet": "Bruno", "date": "2026-12-01"},  # re-parse
                         {"type": "book", "pet": "Bruno", "service": "nail_trim",   # moved dates
                          "date": "2026-12-03", "time": "16:00"})
    scripted_llm(parse=[first, wrong], agent=[ToolCall("get_my_bookings", {"status": "upcoming"}),
                                              ToolCall("cancel_booking", {"booking_ref": "B1001"})])
    assert manager.handle_turn(session, state, "cancel friday's bath and book a nail trim "
                                               "sunday 4pm") == "Which pet is this for?"
    manager.handle_turn(session, state, "Bruno")
    assert [(g["type"], g["date"]) for g in state.goals] == [("cancel", "2026-12-04"),
                                                              ("book", "2026-12-06")]


def test_confirm_no_drops_the_whole_task(session, state):
    _pending_booking(state)
    state.goals = [{"type": "book"}]
    confirm.handle(state, "no", session)
    assert state.pending is None and state.goals == [] and state.scratchpad == []


def test_guard_unknown_ref_in_success_claim_is_false_success(session, state):
    reply = "Your bath for Bruno is booked, ref B1008."
    assert guard.check(reply, state, session) == templates.nothing_changed()


def test_guard_ignores_months_and_service_words(state):
    state.slots["pets"] = [{"pet_id": "P001", "name": "Bruno"}]
    ok = "Free slots for December: 11:00 am. Shall I hold one for Christmas or for Groomer Ravi?"
    assert guard.check(ok, state) == ok


# --- guard -------------------------------------------------------------------------------------

def test_guard_blocks_false_booked(session, state, read_log):
    assert guard.check("Great, Bruno is booked!", state, session) == templates.nothing_changed()
    assert any(l["event"] == "guard" and l["action"] == "blocked_false_success"
               for l in read_log())


def test_guard_allows_negated_claim(state):
    reply = "Sorry, I couldn't book that, so it is not booked."
    assert guard.check(reply, state) == reply


def test_guard_blocks_claim_when_write_failed(state):
    state.turn_results = [asdict(Result("unavailable", "book_grooming"))]
    reply = guard.check("Your booking is confirmed.", state)
    assert "confirmed" not in reply and reply.endswith(templates.nothing_changed())


def test_guard_shows_refusal_reason_instead_of_invented_ref(state):
    reason = "This pet already has 2 upcoming bookings."
    state.turn_results = [asdict(Result("refused", "book_grooming", error=reason))]
    reply = guard.check("Sorry, Bruno has too many bookings, see B1234.", state)
    assert reason in reply and "B1234" not in reply and reply != guard.NOT_YOURS


def test_guard_allows_real_success(state):
    state.turn_results = [asdict(Result("ok", "book_grooming", {"booking_ref": "B9999",
                                                                 "pet": "Bruno"}))]
    assert guard.check("Bruno is booked, ref B9999.", state) == "Bruno is booked, ref B9999."


def test_guard_blocks_other_customers_ref(state):
    assert guard.check("Your booking B4321 is on Monday.", state) == guard.NOT_YOURS


def test_guard_blocks_other_customers_pet_when_pets_known(state):
    state.slots["pets"] = [{"pet_id": "P001", "name": "Bruno"}]
    assert guard.check("I found a slot for Luna on Mon 21 Dec.", state) == guard.NOT_YOURS
    ok = "I found a slot for Bruno on Mon 21 Dec."
    assert guard.check(ok, state) == ok


# --- whole turns, restart and logging ------------------------------------------------------------

def test_full_booking_turns_and_log(session, state, scripted_llm, read_log):
    llm = scripted_llm(parse=[parse_answer(BOOK)], agent=[CHECK, BOOK_CALL])
    first = manager.handle_turn(session, state, "Book a full groom for Bruno on Dec 21 at 10am")
    assert first.startswith("Please confirm:")
    second = manager.handle_turn(session, state, "yes")
    assert "booked" in second and state.pending is None
    assert set(state.slots) <= {"pets"}          # task slots cleared; the pet list is kept
    log = read_log()
    assert sum(l["event"] == "llm" for l in log) == len(llm.calls) == 3   # reply after the write: code
    tools = [l["tool"] for l in log if l["event"] == "tool"]
    assert tools[-2:] == ["check_slots", "book_grooming"] and tools.count("book_grooming") == 1
    assert all(l["cust"].startswith("h:") and "C001" not in str(l) for l in log)
    assert [l["turn"] for l in log if l["event"] == "turn"] == [1, 2]


def test_missing_details_are_asked_and_kept(session, state, scripted_llm):
    scripted_llm(parse=[parse_answer({"type": "book", "pet": "Bruno", "service": "nail_trim"},
                                     missing=["date", "time"])])
    reply = manager.handle_turn(session, state, "Book a nail trim for Bruno")
    assert reply == "Which date and time would you like?"
    assert state.slots["pet"] == "Bruno" and state.slots["service"] == "nail_trim"
    assert set(state.slots) <= {"pet", "service", "pets"}   # pets: list cached by the validator


def test_out_of_scope_makes_no_tool_call(session, state, scripted_llm, gateway_spy):
    scripted_llm(parse=[parse_answer({"type": "out_of_scope"})])
    assert manager.handle_turn(session, state, "Is my dog sick?") == templates.out_of_scope()
    assert gateway_spy == []


def test_restart_resumes_pending(session, state, scripted_llm, gateway_spy):
    llm = scripted_llm(parse=[parse_answer(BOOK)], agent=[CHECK, BOOK_CALL])
    manager.handle_turn(session, state, "Book a full groom for Bruno on Dec 21 at 10am")
    key = state.pending["idem_key"]

    # restart: new process, new Session object, a later date
    again = Session(id=state_store.new_session_id(), customer_id="C001", customer_name="Asha",
                    date="2026-12-02", now="2026-12-02T09:00", exp="test")
    resumed = state_store.load_or_create("C001", again)
    assert again.id == session.id and resumed.pending["idem_key"] == key
    assert "Shall I confirm it?" in templates.greeting("Asha", resumed, [], returning=True)

    llm.queues["agent"].append(DONE)
    reply = manager.handle_turn(again, resumed, "yes")
    assert "booked" in reply
    assert gateway_spy[-1] == ("book_grooming", BOOK_CALL.args, key)


def test_no_pending_means_new_session(session, state):
    nxt = Session(id=state_store.new_session_id(), customer_id="C001", customer_name="Asha",
                  date="2026-12-02", now="2026-12-02T09:00")
    state_store.load_or_create("C001", nxt)
    assert nxt.id != session.id


# --- baseline (Task 3c) ---------------------------------------------------------------------------

def test_baseline_refuses_taken_time_without_alternatives(session, state, scripted_llm):
    llm = scripted_llm(agent=[])
    reply = baseline.run(Parsed([Intent(**BOOK)]), state, session)       # 10:00 is not free
    assert reply == baseline.NOT_FREE and state.pending is None and llm.calls == []


def test_baseline_books_free_time_without_llm(session, state, scripted_llm):
    CFG["agent"]["mode"] = "baseline"
    llm = scripted_llm(agent=[])
    reply = baseline.run(Parsed([Intent(**{**BOOK, "time": "14:00"})]), state, session)
    assert reply.startswith("Please confirm:") and state.pending["tool"] == "book_grooming"
    done = confirm.handle(state, "yes", session)
    assert "is booked" in done and llm.calls == []


def test_baseline_mode_is_used_by_manager(session, state, scripted_llm, read_log):
    CFG["agent"]["mode"] = "baseline"
    scripted_llm(parse=[parse_answer(BOOK)], agent=[])
    assert manager.handle_turn(session, state, "Book ...") == baseline.NOT_FREE


def test_baseline_cancel_asks_to_confirm(session, state, scripted_llm):
    scripted_llm(agent=[])
    reply = baseline.run(parsed("cancel", booking_ref="B1001"), state, session)
    assert reply.startswith("Please confirm: cancel the bath for Bruno")


# --- config, CLI helpers, case file --------------------------------------------------------------

def test_apply_overrides_parses_types():
    before = config_hash()
    apply_overrides(["agent.max_steps=4", "agent.fast_path=false",
                     "reliability.retry_waits_s=[1, 2]", "new.nested.key=abc"])
    assert CFG["agent"]["max_steps"] == 4 and CFG["agent"]["fast_path"] is False
    assert CFG["reliability"]["retry_waits_s"] == [1, 2] and CFG["new"]["nested"]["key"] == "abc"
    assert config_hash() != before


@pytest.mark.parametrize("raw, cid", [("10", "C010"), ("C10", "C010"), ("C-10", "C010"),
                                      ("c010", "C010"), ("1", "C001"), ("abc", None),
                                      ("0", None), ("1000", None)])
def test_normalise_customer_id(raw, cid):
    assert cli.normalise_customer_id(raw) == cid


def test_session_now():
    assert cli.session_now("2026-12-05", None, "2026-12-05", "15:42") == "2026-12-05T15:42"
    assert cli.session_now("2026-12-01", None, "2026-12-05", "15:42") == "2026-12-01T10:00"
    assert cli.session_now("2026-12-01", "09:30", "2026-12-05", "15:42") == "2026-12-01T09:30"


def test_cli_fake_booking_end_to_end(monkeypatch, capsys):
    answers = iter(["Book a full groom for Bruno on Dec 21 at 10am", "yes", "exit"])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
    cli.main(["--fake", "--customer", "1", "--date", "2026-12-01"])
    out = capsys.readouterr().out
    name = catalog.get_customer("C001")["name"]
    assert f"Hi {name}" in out and "Please confirm:" in out
    assert "booked" in out and REF.search(out)


def test_cli_rejects_unknown_customer(capsys):
    cli.main(["--fake", "--customer", "77", "--date", "2026-12-01"])
    assert "can't find customer" in capsys.readouterr().out


CASE_KEYS = {"id", "category", "customer"}
CATEGORIES = {"simple", "missing_details", "multi_ask", "out_of_scope", "multi_step",
              "business_rule", "failure", "returning_customer"}


def test_a_multistep_cases_are_well_formed():
    cases = yaml.safe_load((Path(__file__).parent / "cases" / "a_multistep.yaml").read_text())
    assert len(cases) == 6 and len({c["id"] for c in cases}) == 6
    for case in cases:
        assert CASE_KEYS <= case.keys() and case["category"] in CATEGORIES
        assert ("turns" in case) != ("sessions" in case)
        sessions = case.get("sessions") or [case]
        for s in sessions:
            assert s["session_date"] and s["turns"]
            assert all("user" in t and "expect" in t for t in s["turns"])
        assert "bookings_added" in case["end_state"]


# --- final-eval fixes: cancel by code, replies after a write, bare yes ------------------------

def test_cancel_goal_is_looked_up_by_code_without_the_model(session, state, scripted_llm):
    llm = scripted_llm(agent=[ToolCall("get_my_pets", {}, "p")])   # must not be asked
    reply = react.run(Parsed([CANCEL_FRI]), state, session)
    assert reply.startswith("Please confirm:") and "B1001" in reply
    assert state.pending["tool"] == "cancel_booking" and llm.calls == []
    assert [r["tool"] for r in state.turn_results] == ["get_my_bookings"]


def test_cancel_then_book_goes_on_to_the_booking_after_yes(session, state, scripted_llm):
    scripted_llm(agent=[CHECK_11, "11:00 am is free."])     # booking steps, after the cancel
    react.run(Parsed([CANCEL_FRI, BOOK_11]), state, session)
    reply = confirm.handle(state, "yes", session)             # cancel runs, then the booking
    assert reply.startswith("Booking B1001 is cancelled. Please confirm:")
    assert state.pending["tool"] == "book_grooming"


def test_failed_write_after_yes_reports_a_system_problem(session, state, scripted_llm):
    scripted_llm(agent=[CHECK_11, "Free slots: 11:00 am. Want it?"])
    react.run(Parsed([BOOK_11]), state, session)
    gateway.force_failures("book_grooming", 3)
    reply = confirm.handle(state, "yes", session)
    assert "temporarily unavailable" in reply and "booked" not in reply
    assert state.pending is None and not state.goals


def test_refused_write_after_yes_gives_the_rule_reason(session, state):
    state.pending = asdict(Pending(kind="tool", tool="book_grooming", idem_key="k1",
                                   args={"pet_id": "P001", "slot_id": "SL-NOPE",
                                         "service": "full_groom"}, summary="x"))
    reply = confirm.handle(state, "yes", session)
    assert reply.startswith("Sorry, I couldn't complete the booking: I can't find that slot.")
    assert "Nothing has been changed" in reply


def test_failed_slot_check_gets_an_honest_reply_from_code(session, state, scripted_llm):
    scripted_llm(agent=[CHECK_11, "Let's try again later, Bruno will love it!"])
    gateway.force_failures("check_slots", 3)
    reply = react.run(Parsed([BOOK_11]), state, session)
    assert reply == templates.unavailable() and state.pending is None


def test_bare_yes_with_nothing_pending_does_not_rerun_the_last_request(session, state,
                                                                       scripted_llm):
    llm = scripted_llm(parse=[parse_answer(BOOK)])           # what a re-parse would return
    reply = manager.handle_turn(session, state, "yes")
    assert reply == templates.nothing_pending() and llm.calls == []
    assert state.turn_results == []


def test_guard_lets_contractions_through(state):
    state.slots["pets"] = [{"pet_id": "P001", "name": "Bruno"}]
    for reply in (templates.nothing_pending(), "Let's try another time for Bruno's bath."):
        assert guard.check(reply, state) == reply
    assert guard.check("Coco's bath is at 2 pm.", state) == guard.NOT_YOURS   # still blocked


def test_confirmation_names_the_pet_of_the_pet_id(state):
    state.slots.update(pet="Coco", pets=[{"pet_id": "P002", "name": "Coco"},
                                         {"pet_id": "P003", "name": "Milo"}])
    summary = templates.describe_write("book_grooming", {"pet_id": "P003", "slot_id": "x",
                                                         "service": "bath"}, state)
    assert summary.startswith("bath for Milo")
