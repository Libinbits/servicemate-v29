"""Unit tests for owner B: seed data, business rules, tools, schemas.

`b_env` gives every test its own seeded DB with faults off and records log lines in memory
(dummy logger until A's obs/logger.py is merged). test_gateway.py imports these fixtures.
"""
from __future__ import annotations

import copy
import sqlite3
from contextlib import closing

import pytest

from servicemate.config import CFG
from servicemate.core.models import Session, SessionState
from servicemate.db import connection, seed
from servicemate.obs import logger
from servicemate.tools import booking, catalog, gateway, rules, schemas
from servicemate.tools.rules import BusinessRuleError

NOW = "2026-12-01T10:00"
FREE_SLOT = "SL-2026-12-21-1400-Anu"


@pytest.fixture(autouse=True)
def b_env(tmp_path, monkeypatch):
    """Seeded temp DB, faults off, no retry waits, in-memory log. Returns the log list."""
    saved = copy.deepcopy(CFG)
    CFG["app"]["db_path"] = str(tmp_path / "b_test.db")
    CFG["reliability"].update(fault_rate=0.0, retry_waits_s=[0, 0], fail_after_commit=False)
    seed.reset()
    gateway.reset_faults()
    lines: list[dict] = []
    monkeypatch.setattr(logger, "tool", lambda session, tool, attempt, status, error=None, **kw:
                        lines.append({"event": "tool", "tool": tool, "attempt": attempt,
                                      "status": status, "error": error}))
    monkeypatch.setattr(logger, "event", lambda session, name, **fields:
                        lines.append({"event": name, **fields}))
    yield lines
    gateway.reset_faults()
    CFG.clear()
    CFG.update(saved)


@pytest.fixture
def tool_log(b_env):
    """Return the in-memory log lines written during the test."""
    return b_env


@pytest.fixture
def b_session() -> Session:
    """Return a session for C001 (Asha, Bruno) on 2026-12-01 at 10:00."""
    return Session(id="S-B", customer_id="C001", customer_name="Asha",
                   date="2026-12-01", now=NOW, exp="test")


@pytest.fixture
def b_state() -> SessionState:
    """Return a fresh SessionState."""
    return SessionState()


def _rows(sql: str, *params) -> list[sqlite3.Row]:
    with closing(connection.get()) as conn:
        return conn.execute(sql, params).fetchall()


def _slot(slot_id: str) -> dict:
    return dict(_rows("SELECT * FROM slots WHERE slot_id = ?", slot_id)[0])


def _book(slot_id=FREE_SLOT, pet_id="P001", service="full_groom", customer_id="C001",
          idem_key="k1", now=NOW) -> dict:
    return booking.book_grooming(pet_id, slot_id, service, customer_id, idem_key, now)


# --- seed ------------------------------------------------------------------------------------

def test_seed_runs_twice_and_has_the_facts_cases_need():
    seed.reset()
    count = lambda t: _rows(f"SELECT COUNT(*) FROM {t}")[0][0]
    assert (count("customers"), count("pets"), count("groomers"), count("faq")) == (10, 14, 3, 10)
    assert count("slots") == 31 * sum(len(p) for p in seed.GROOMER_DAY.values())
    assert catalog.get_my_pets("C001") == [
        {"pet_id": "P001", "name": "Bruno", "species": "dog", "size": "large"}]
    assert len(catalog.get_my_pets("C002")) == 2
    assert len(_rows("SELECT * FROM pets WHERE size = 'large'")) >= 3
    assert catalog.get_customer("C001")["name"] == "Asha" and catalog.get_customer("C077") is None
    b1001 = booking.get_my_bookings("C001", "upcoming", NOW)[0]
    assert (b1001["booking_ref"], b1001["date"], b1001["start"]) == ("B1001", "2026-12-04", "11:00")


def test_seed_all_10am_90min_slots_on_21_dec_are_taken():
    tens = _rows("SELECT slot_id FROM slots WHERE date = '2026-12-21' AND start = '10:00' "
                 "AND minutes = 90")
    assert tens and all(_rows("SELECT 1 FROM bookings WHERE slot_id = ? AND status = 'booked'",
                              r["slot_id"]) for r in tens)


def test_every_seed_slot_is_within_opening_hours():
    for groomer, pattern in seed.GROOMER_DAY.items():
        for start, minutes in pattern:
            rules.check_within_hours(start, minutes)


# --- rules ------------------------------------------------------------------------------------

@pytest.mark.parametrize("start, minutes", [("08:30", 45), ("18:30", 45), ("18:00", 90)])
def test_outside_hours_refused(start, minutes):
    with pytest.raises(BusinessRuleError, match="open"):
        rules.check_within_hours(start, minutes)


def test_past_refused():
    with pytest.raises(BusinessRuleError, match="passed"):
        rules.check_not_past("2026-12-01", "09:00", NOW)
    rules.check_not_past("2026-12-01", "10:00", NOW)


def test_large_dog_cannot_take_45_minute_slot():
    bruno = catalog.get_pet("P001")
    with pytest.raises(BusinessRuleError, match="large dog"):
        rules.check_slot_fits("nail_trim", {"minutes": 45}, bruno)
    rules.check_slot_fits("nail_trim", {"minutes": 90}, bruno)


def test_service_must_fit_slot():
    coco = catalog.get_pet("P002")
    with pytest.raises(BusinessRuleError, match="doesn't fit"):
        rules.check_slot_fits("haircut", {"minutes": 45}, coco)
    rules.check_slot_fits("nail_trim", {"minutes": 45}, coco)


def test_active_limit():
    with closing(connection.get()) as conn:
        with pytest.raises(BusinessRuleError, match="2 upcoming"):
            rules.check_active_limit(conn, "P004", NOW)            # Rocky: B1002 + B1004
        rules.check_active_limit(conn, "P004", "2026-12-16T10:00")  # B1004 is past by then
        rules.check_active_limit(conn, "P001", NOW)


def test_no_overlap_for_same_pet():
    with closing(connection.get()) as conn:
        with pytest.raises(BusinessRuleError, match="already has a booking at 11:00"):
            rules.check_no_overlap(conn, "P001", _slot("SL-2026-12-04-1130-Anu"))
        rules.check_no_overlap(conn, "P001", _slot("SL-2026-12-04-1400-Anu"))


def test_cancel_cutoff():
    b = {"date": "2026-12-04", "start": "11:00"}
    with pytest.raises(BusinessRuleError, match="2 hours"):
        rules.check_cancel_cutoff(b, "2026-12-04T09:30")
    with pytest.raises(BusinessRuleError):
        rules.check_cancel_cutoff(b, "2026-12-05T10:00")
    rules.check_cancel_cutoff(b, "2026-12-04T09:00")


# --- read tools ----------------------------------------------------------------------------------

def test_check_slots_large_dog_gets_only_90_minute_slots_nearest_first():
    out = booking.check_slots("2026-12-21", "nail_trim", "P001", "C001", time="10:00", now=NOW)
    assert out["requested_free"] is False
    assert 0 < len(out["free"]) <= booking.MAX_FREE
    assert all(s["minutes"] == 90 for s in out["free"])
    starts = [rules.to_minutes(s["start"]) for s in out["free"]]
    assert [abs(m - 600) for m in starts] == sorted(abs(m - 600) for m in starts)
    assert {"11:30", "14:00"} <= {s["start"] for s in out["free"]}


def test_check_slots_requested_free_and_small_pet_gets_short_slots():
    out = booking.check_slots("2026-12-21", "bath", "P002", "C002", time="09:00", now=NOW)
    assert out["requested_free"] is True and out["free"][0]["start"] == "09:00"
    assert any(s["minutes"] == 45 for s in out["free"])


def test_check_slots_hides_past_and_taken_slots():
    out = booking.check_slots("2026-12-01", "full_groom", "P001", "C001", now="2026-12-01T15:00")
    assert all(s["start"] >= "15:00" for s in out["free"])
    out = booking.check_slots("2026-12-21", "full_groom", "P001", "C001", time="10:00", now=NOW)
    assert not any(s["start"] == "10:00" for s in out["free"])
    with pytest.raises(BusinessRuleError, match="passed"):
        booking.check_slots("2026-11-30", "bath", "P001", "C001", now=NOW)


def test_get_my_bookings_upcoming_vs_all():
    assert booking.get_my_bookings("C002", "upcoming", NOW) == []
    assert [b["status"] for b in booking.get_my_bookings("C002", "all", NOW)] == ["cancelled"]
    assert booking.get_my_bookings("C001", "upcoming", "2026-12-05T10:00") == []


def test_faq_best_match_or_none():
    assert "09:00" in catalog.get_faq("When do you open?", "C001")["answer"]
    assert "2 hours" in catalog.get_faq("what's the cancellation policy", "C001")["answer"]
    assert catalog.get_faq("tell me a joke", "C001") is None


# --- write tools ----------------------------------------------------------------------------------

def test_book_creates_one_row_with_new_ref():
    b = _book()
    assert b == {"booking_ref": "B1007", "pet": "Bruno", "service": "full_groom",
                 "date": "2026-12-21", "start": "14:00", "groomer": "Anu"}
    assert len(_rows("SELECT * FROM bookings WHERE idem_key = 'k1'")) == 1


def test_idempotent_book_returns_same_ref_and_no_new_row():
    first, again = _book(), _book()
    assert first == again
    assert len(_rows("SELECT * FROM bookings WHERE slot_id = ?", FREE_SLOT)) == 1


def test_book_taken_slot_refused():
    _book()
    with pytest.raises(BusinessRuleError, match="taken"):
        _book(pet_id="P002", customer_id="C002", service="bath", idem_key="k2")


@pytest.mark.parametrize("kwargs, match", [
    ({"slot_id": "SL-2026-12-21-1300-Anu", "service": "nail_trim"}, "large dog"),
    ({"slot_id": "SL-2026-12-01-0900-Anu"}, "passed"),
    ({"pet_id": "P004", "customer_id": "C003", "slot_id": "SL-2026-12-22-1100-Ravi"}, "2 upcoming"),
    ({"pet_id": "P002"}, "can't find that pet"),
    ({"slot_id": "SL-2026-12-21-1400-Nobody"}, "can't find that slot"),
])
def test_book_rules_refuse(kwargs, match):
    with pytest.raises(BusinessRuleError, match=match):
        _book(**kwargs)
    assert len(_rows("SELECT * FROM bookings")) == len(seed.BOOKINGS)


def test_cancel_is_idempotent():
    assert booking.cancel_booking("B1001", "C001", "c1", NOW) == \
        {"booking_ref": "B1001", "status": "cancelled"}
    assert booking.cancel_booking("B1001", "C001", "c1", NOW)["status"] == "cancelled"
    assert booking.get_my_bookings("C001", "upcoming", NOW) == []


def test_cancel_refuses_other_customer_and_cutoff():
    with pytest.raises(BusinessRuleError, match="can't find booking"):
        booking.cancel_booking("B1001", "C002", "c1", NOW)
    with pytest.raises(BusinessRuleError, match="2 hours"):
        booking.cancel_booking("B1001", "C001", "c1", "2026-12-04T10:00")


# --- schemas -------------------------------------------------------------------------------------

def test_schemas_hide_injected_args_and_respect_exclude():
    text = str(schemas.for_llm())
    assert "customer_id" not in text and "idem_key" not in text and "now" not in text
    names = [s["function"]["name"] for s in schemas.for_llm(["check_slots"])]
    assert "check_slots" not in names and set(names) | {"check_slots"} == set(gateway.TOOLS)
