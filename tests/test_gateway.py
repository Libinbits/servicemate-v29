"""Gateway tests for owner B: retries, stop after 3, idempotency, refusals, input checks."""
from __future__ import annotations

import inspect
from contextlib import closing

import pytest

from servicemate.config import CFG
from servicemate.core.models import SessionState
from servicemate.db import connection
from servicemate.tools import gateway
from tests.test_tools import FREE_SLOT, b_env, b_session, b_state, tool_log  # noqa: F401

CHECK = {"date": "2026-12-21", "service": "full_groom", "pet_id": "P001", "time": "10:00"}
BOOK = {"pet_id": "P001", "slot_id": FREE_SLOT, "service": "full_groom"}


@pytest.fixture
def calls(monkeypatch) -> dict:
    """Count real executions of each tool function (after fault injection). Returns the counter."""
    counter: dict[str, int] = {}
    for name, fn in list(gateway.TOOLS.items()):
        def wrapped(*a, _fn=fn, _name=name, **kw):
            counter[_name] = counter.get(_name, 0) + 1
            return _fn(*a, **kw)
        wrapped.__signature__ = inspect.signature(fn)
        monkeypatch.setitem(gateway.TOOLS, name, wrapped)
    return counter


def _tool_lines(log, tool):
    return [(l["attempt"], l["status"]) for l in log if l["event"] == "tool" and l["tool"] == tool]


def _booking_rows(idem_key: str) -> int:
    with closing(connection.get()) as conn:
        return conn.execute("SELECT COUNT(*) FROM bookings WHERE idem_key = ?",
                            (idem_key,)).fetchone()[0]


def test_one_failure_is_retried_and_succeeds(b_session, b_state, tool_log):
    gateway.force_failures("check_slots", 1)
    r = gateway.call("check_slots", CHECK, b_session, b_state)
    assert r.status == "ok" and r.attempts == 2 and r.data["free"]
    assert _tool_lines(tool_log, "check_slots") == [(1, "fail"), (2, "ok")]
    assert any(l["event"] == "recovery" and l["attempts"] == 2 for l in tool_log)
    assert b_state.blocked_tools == []


def test_three_failures_block_the_tool_with_no_fourth_call(b_session, b_state, tool_log, calls):
    gateway.force_failures("check_slots", 5)
    r = gateway.call("check_slots", CHECK, b_session, b_state)
    assert r.status == "unavailable" and r.attempts == 3
    assert b_state.blocked_tools == ["check_slots"]
    assert _tool_lines(tool_log, "check_slots") == [(1, "fail"), (2, "fail"), (3, "fail")]
    assert calls.get("check_slots", 0) == 0
    again = gateway.call("check_slots", CHECK, b_session, b_state)
    assert again.status == "unavailable" and again.attempts == 0
    assert len(_tool_lines(tool_log, "check_slots")) == 3
    assert gateway._forced["check_slots"] == 2


def test_fail_after_commit_gives_one_booking_reported_ok(b_session, b_state, tool_log, calls):
    CFG["reliability"]["fail_after_commit"] = True
    r = gateway.call("book_grooming", BOOK, b_session, b_state, idem_key="key-1")
    assert r.status == "ok" and r.attempts == 2 and r.data["booking_ref"] == "B1007"
    assert calls["book_grooming"] == 2 and _booking_rows("key-1") == 1
    assert _tool_lines(tool_log, "book_grooming") == [(1, "fail"), (2, "ok")]


def test_fail_after_commit_cancel_is_reported_once(b_session, b_state):
    CFG["reliability"]["fail_after_commit"] = True
    r = gateway.call("cancel_booking", {"booking_ref": "B1001"}, b_session, b_state, idem_key="c-1")
    assert r.status == "ok" and r.data == {"booking_ref": "B1001", "status": "cancelled"}


def test_business_rule_is_refused_and_not_retried(b_session, b_state, tool_log, calls):
    b_session.customer_id, b_session.customer_name = "C003", "Priya"
    r = gateway.call("book_grooming", {**BOOK, "pet_id": "P004", "slot_id": "SL-2026-12-22-1100-Ravi"},
                     b_session, b_state, idem_key="key-2")
    assert r.status == "refused" and r.attempts == 1 and "2 upcoming" in r.error
    assert calls["book_grooming"] == 1
    assert _tool_lines(tool_log, "book_grooming") == [(1, "refused")]
    assert b_state.blocked_tools == []


def test_refusal_after_a_transient_failure_stops_retrying(b_session, b_state, tool_log):
    gateway.force_failures("cancel_booking", 1)
    b_session.now = "2026-12-04T10:00"
    r = gateway.call("cancel_booking", {"booking_ref": "B1001"}, b_session, b_state, idem_key="c")
    assert r.status == "refused" and r.attempts == 2 and "2 hours" in r.error
    assert _tool_lines(tool_log, "cancel_booking") == [(1, "fail"), (2, "refused")]


@pytest.mark.parametrize("tool, args", [
    ("check_slots", {**CHECK, "pet_id": "P002"}),
    ("book_grooming", {**BOOK, "pet_id": "P002"}),
    ("cancel_booking", {"booking_ref": "B1005"}),
    ("cancel_booking", {"booking_ref": "B9998"}),
])
def test_other_customers_pet_or_booking_is_refused(b_session, b_state, calls, tool, args):
    r = gateway.call(tool, args, b_session, b_state, idem_key="k")
    assert r.status == "refused" and "can't find" in r.error
    assert calls.get(tool, 0) == 0


@pytest.mark.parametrize("args", [
    {**CHECK, "date": "21 Dec"},
    {**CHECK, "service": "massage"},
    {**CHECK, "time": "2pm"},
    {**CHECK, "customer_id": "C002"},
    {"date": "2026-12-21"},
])
def test_bad_input_is_an_error_without_running_the_tool(b_session, b_state, calls, args):
    r = gateway.call("check_slots", args, b_session, b_state)
    assert r.status == "error" and "invalid arguments" in r.error
    assert calls == {}


def test_input_is_normalised(b_session, b_state):
    r = gateway.call("check_slots", {**CHECK, "service": "Full Groom", "pet_id": "p001", "time": ""},
                     b_session, b_state)
    assert r.status == "ok" and r.data["requested_free"] is False


def test_write_without_idem_key_and_unknown_tool_are_errors(b_session, b_state, calls):
    assert gateway.call("book_grooming", BOOK, b_session, b_state).status == "error"
    assert gateway.call("drop_tables", {}, b_session, b_state).status == "error"
    assert calls == {}


def test_injected_args_come_from_the_session(b_session, b_state):
    r = gateway.call("get_my_bookings", {"status": "all"}, b_session, b_state)
    assert [b["booking_ref"] for b in r.data] == ["B1001"]
    b_session.now = "2026-12-05T10:00"
    assert gateway.call("get_my_bookings", {}, b_session, b_state).data == []


def test_retry_waits_come_from_config(b_session, b_state, monkeypatch):
    waits = []
    monkeypatch.setattr(gateway.time, "sleep", waits.append)
    CFG["reliability"]["retry_waits_s"] = [0.5, 1.0]
    gateway.force_failures("get_my_pets", 3)
    gateway.call("get_my_pets", {}, b_session, b_state)
    assert waits == [0.5, 1.0]


def test_random_faults_are_reproducible_with_the_seed(b_session):
    CFG["reliability"]["fault_rate"] = 0.5

    def run() -> list[tuple[str, int]]:
        gateway.reset_faults()
        out = []
        for _ in range(10):
            r = gateway.call("get_my_pets", {}, b_session, SessionState())
            out.append((r.status, r.attempts))
        return out

    first = run()
    assert first == run()
    assert any(a > 1 for _, a in first)
