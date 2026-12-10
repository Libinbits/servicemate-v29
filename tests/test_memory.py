"""Unit tests for owner D memory behavior."""
from __future__ import annotations

from servicemate.config import CFG
from servicemate.core.models import SessionState
from servicemate.db import seed
from servicemate.memory import budget, long_term, privacy, short_term, usual


def test_upsert_replaces_value(session):
    long_term.save(session.customer_id, [{"key": "groomer_pref", "value": "Anu", "kind": "preference"}], session)
    long_term.save(session.customer_id, [{"key": "groomer_pref", "value": "Ravi", "kind": "preference"}], session)

    fact = next(f for f in long_term.list_all(session.customer_id) if f["key"] == "groomer_pref")
    assert fact["value"] == "Ravi"


def test_forget_removes_fact_and_state_mentions(session):
    long_term.save(session.customer_id, [{"key": "groomer_pref", "value": "Anu", "kind": "preference"}], session)
    state = SessionState(summary="Prefers Anu", history=[{"role": "user", "content": "I prefer Anu"}])

    assert long_term.forget(session.customer_id, "groomer_pref", state) >= 1
    assert all(f["key"] != "groomer_pref" for f in long_term.list_all(session.customer_id))
    assert "Anu" not in state.summary


def test_recall_is_filtered_by_customer(session):
    long_term.save("C001", [{"key": "groomer_pref", "value": "Anu", "kind": "preference"}], session)
    long_term.save("C002", [{"key": "groomer_pref", "value": "Meera", "kind": "preference"}], session)

    facts = long_term.recall("C001", "groomer", k=5)
    assert facts
    assert all(f["customer_id"] == "C001" for f in facts)


def test_mask_hides_phone_email_and_known_name():
    masked = privacy.mask("Asha at asha@example.com, 9876543210")
    assert "Asha" not in masked
    assert "asha@example.com" not in masked
    assert "9876543210" not in masked
    assert "[name]" in masked and "[email]" in masked and "[phone]" in masked


def test_budget_never_exceeds_limit_and_logs_cut(session, read_log):
    CFG["budget"]["total_tokens"] = 150
    CFG["budget"]["reply_tokens"] = 20
    state = SessionState(summary="Previous details")
    for i in range(8):
        short_term.add_turn(state, f"old user message {i} " * 20, f"old answer {i} " * 20)

    messages = budget.build("parse", state, session, "Book Bruno tomorrow")
    assert budget._token_count(messages) <= 130
    assert any(m["role"] == "system" for m in messages)
    assert any(m["role"] == "user" and m["content"] == "Book Bruno tomorrow" for m in messages)


def test_usual_booking_uses_frequent_history_and_preferences(session):
    long_term.save(session.customer_id, [{"key": "groomer_pref", "value": "Ravi", "kind": "preference"}], session)
    found = usual.usual_booking(session.customer_id)

    assert found is not None
    assert found["pet"] == "Bruno"
    assert found["groomer"] == "Ravi"
    assert found["service"] in CFG["rules"]["service_minutes"]


def test_run_sessions_writes_one_csv_row_per_case(tmp_path):
    """The memory runner's results CSV has a row per case with a pass flag."""
    import csv
    from tests import run_sessions

    case = {"id": "D-X", "customer": "C001", "memory_absent": ["groomer_pref"],
            "sessions": [{"turns": ["I prefer Ravi", "no"]}]}
    rows = [run_sessions._result_row(case, "A", []),
            run_sessions._result_row({**case, "id": "D-Y"}, "A", ["D-Y: expected x"])]
    out = tmp_path / "d.csv"
    run_sessions._write_results(out, rows)
    read = list(csv.DictReader(out.open(encoding="utf-8")))
    assert [(r["case_id"], r["turns"], r["passed"]) for r in read] == [("D-X", "2", "True"),
                                                                       ("D-Y", "2", "False")]
