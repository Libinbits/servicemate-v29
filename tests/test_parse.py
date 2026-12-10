"""Focused tests for C's date resolution, output validation, and recovery."""
from __future__ import annotations

import json
from pathlib import Path
from types import ModuleType, SimpleNamespace

import yaml

from servicemate.core.models import LLMResponse, Session, SessionState
from servicemate.llm import client, fake
from servicemate.nlu import dates
from servicemate.nlu.parse import parse
from servicemate.nlu.validator import validate


def _session() -> Session:
    """Return a fixed session for deterministic NLU tests."""
    return Session("S-TEST", "C001", "Asha", "2026-12-01", "2026-12-01T10:00")


def test_relative_date_and_time_resolution():
    """Resolve relative date and common clock expressions."""
    assert dates.resolve("tomorrow", "2026-12-01") == "2026-12-02"
    assert dates.resolve("2026-12-21", "2026-12-01") == "2026-12-21"
    assert dates.resolve_time("2 pm") == "14:00"
    assert dates.resolve_time("09:30") == "09:30"


def test_validator_rejects_past_date():
    """Reject an explicit appointment date earlier than the session date."""
    state = SessionState(slots={"pets": [{"name": "Bruno"}]})
    raw = json.dumps({
        "intents": [{
            "type": "book", "pet": "Bruno", "service": "bath",
            "date": "2026-11-30", "time": "10:00",
        }]
    })
    parsed, errors = validate(raw, state, _session())
    assert parsed is None
    assert any("before the session date" in error for error in errors)


def test_validator_rejects_unknown_pet():
    """Reject a pet not present in the session customer's roster."""
    state = SessionState(slots={"pets": [{"name": "Bruno"}]})
    raw = json.dumps({"intents": [{"type": "book", "pet": "Rocky"}]})
    parsed, errors = validate(raw, state, _session())
    assert parsed is None
    assert any("not on this account" in error for error in errors)


def test_validator_preserves_intent_order_and_recomputes_missing():
    """Keep distinct asks ordered and derive missing details in code."""
    state = SessionState(slots={"pets": [{"name": "Bruno"}]})
    raw = json.dumps({
        "intents": [
            {"type": "faq", "query": "opening hours"},
            {"type": "book", "pet": "Bruno", "service": "bath"},
        ],
        "missing": [],
    })
    parsed, errors = validate(raw, state, _session())
    assert errors == []
    assert parsed is not None
    assert [intent.type for intent in parsed.intents] == ["faq", "book"]
    assert parsed.missing == ["date", "time"]


def test_validator_ignores_malformed_model_missing():
    """A good parse is kept even if the model writes objects in "missing" (code recomputes it)."""
    state = SessionState(slots={"pets": [{"name": "Bruno"}]})
    raw = json.dumps({
        "intents": [
            {"type": "cancel", "pet": "Bruno", "service": "bath", "date": "2026-12-04"},
            {"type": "book", "pet": "Bruno", "service": "nail_trim", "date": "2026-12-06",
             "time": "16:00"},
        ],
        "missing": [{"intent": "cancel", "field": "time"}, {"intent": "book", "field": None}],
    })
    parsed, errors = validate(raw, state, _session())
    assert errors == []
    assert [intent.type for intent in parsed.intents] == ["cancel", "book"]
    assert parsed.missing == []


def test_parse_repairs_invalid_json_then_falls_back(monkeypatch):
    """Try one repair after invalid JSON and return a fallback if it also fails."""
    responses = iter([
        LLMResponse("{", None, 1, 1, 0),
        LLMResponse("{", None, 1, 1, 0),
    ])
    calls = []
    monkeypatch.setattr("servicemate.nlu.parse.client.chat",
                        lambda *args, **kwargs: (calls.append(kwargs["kind"]) or next(responses)))
    monkeypatch.setattr("servicemate.nlu.parse.logger.event", lambda *args, **kwargs: None)
    parsed = parse("Book a bath", SessionState(), _session())
    assert calls == ["parse", "repair"]
    assert parsed.intents == []
    assert parsed.fallback_question


def test_parse_uses_selected_prompt_and_returns_validated_intents(monkeypatch):
    """Include the selected parsing prompt and return a valid first response."""
    from servicemate.config import CFG

    messages_seen = []
    monkeypatch.setitem(CFG["prompts"], "few_shot", False)
    monkeypatch.setattr(
        "servicemate.nlu.parse.client.chat",
        lambda messages, **kwargs: (
            messages_seen.extend(messages)
            or LLMResponse('{"intents":[{"type":"faq","query":"hours"}]}', None, 10, 5, 1)
        ),
    )
    monkeypatch.setattr("servicemate.nlu.parse.logger.event", lambda *args, **kwargs: None)
    parsed = parse("What are your hours?", SessionState(), _session())
    assert [intent.type for intent in parsed.intents] == ["faq"]
    assert parsed.missing == []
    assert "2026-12-01" in messages_seen[0]["content"]
    assert "Examples:" not in messages_seen[0]["content"]


def test_fake_parser_matches_c_nlu_case_shapes():
    """Keep the deterministic fake aligned with all committed C NLU examples."""
    cases = yaml.safe_load(
        Path("tests/cases/c_nlu.yaml").read_text(encoding="utf-8")
    )
    for case in cases:
        for turn in case["turns"]:
            state = SessionState(slots={"pets": [{"name": "Bruno"}]})
            session = Session("S-CASE", case["customer"], "Asha", case["session_date"],
                              f"{case['session_date']}T{case['session_time']}")
            response = fake.respond(
                [{"role": "user", "content": turn["user"]}], kind="parse"
            )
            parsed, errors = validate(response.text, state, session)
            assert errors == [], case["id"]
            assert parsed is not None, case["id"]
            assert [intent.type for intent in parsed.intents] == turn["expect"]["intents"], case["id"]
            assert parsed.missing == turn["expect"].get("missing", []), case["id"]


def test_eval_runner_treats_yaml_off_as_false(monkeypatch):
    """Accept PyYAML's boolean interpretation of the unquoted `off` value."""
    from servicemate.config import CFG
    from servicemate.tools import gateway
    from tests.run_eval import _apply_faults

    baseline = dict(CFG["reliability"])
    monkeypatch.setitem(CFG["reliability"], "fault_rate", baseline["fault_rate"])
    monkeypatch.setattr(gateway, "reset_faults", lambda: None)
    _apply_faults({"id": "C-NLU-TEST", "faults": False}, baseline)
    assert CFG["reliability"]["fault_rate"] == 0


def test_eval_baseline_booking_count_isolated_from_case_faults(monkeypatch):
    """Disable and reset injected faults around the out-of-band baseline read."""
    from copy import deepcopy

    from servicemate.config import CFG
    from tests import run_eval

    reliability_baseline = deepcopy(CFG["reliability"])
    monkeypatch.setitem(CFG["reliability"], "fault_rate", 0.9)
    monkeypatch.setitem(CFG["reliability"], "fail_after_commit", True)
    reset_calls = []
    monkeypatch.setattr(run_eval.gateway, "reset_faults",
                        lambda: reset_calls.append("reset"))

    def count_bookings(session, state):
        assert CFG["reliability"]["fault_rate"] == 0
        assert CFG["reliability"]["fail_after_commit"] is False
        return 2

    monkeypatch.setattr(run_eval, "_booking_count", count_bookings)
    result = run_eval._baseline_booking_count(
        _session(), SessionState(), reliability_baseline
    )
    assert result == 2
    assert reset_calls == ["reset", "reset"]
    assert CFG["reliability"]["fault_rate"] == 0.9
    assert CFG["reliability"]["fail_after_commit"] is True


def test_llm_client_fake_mode_logs_and_returns_response(monkeypatch):
    """Route fake mode through the same response and logging contract."""
    from servicemate.config import CFG

    monkeypatch.setitem(CFG["app"], "fake", True)
    calls = []
    monkeypatch.setattr(client.logger, "llm", lambda *args: calls.append(args))
    response = client.chat(
        [{"role": "user", "content": "What are your opening hours?"}],
        kind="parse",
        session=_session(),
    )
    assert json.loads(response.text)["intents"][0]["type"] == "faq"
    assert response.prompt_tokens > 0
    assert calls[0][1:4] == ("parse", "parse_v2.md", "fake")


def test_llm_client_returns_first_tool_call_without_executing(monkeypatch):
    """Pass configured generation options and expose only the first tool call."""
    import sys

    from servicemate.config import CFG

    monkeypatch.setitem(CFG["app"], "fake", False)
    monkeypatch.setenv("MODEL_A_API_KEY", "test-token")
    tool_call = SimpleNamespace(
        id="call-1",
        function=SimpleNamespace(name="get_faq", arguments='{"query":"hours"}'),
    )
    response = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=None,
                                                           tool_calls=[tool_call]))],
        usage=SimpleNamespace(prompt_tokens=21, completion_tokens=4),
    )
    request = {}

    class FakeOpenAI:
        """Minimal OpenAI-compatible SDK double."""

        def __init__(self, **kwargs):
            self.chat = SimpleNamespace(
                completions=SimpleNamespace(
                    create=lambda **options: (request.update(options) or response)
                )
            )

    fake_openai = ModuleType("openai")
    fake_openai.APIError = type("APIError", (Exception,), {})
    fake_openai.OpenAI = FakeOpenAI
    monkeypatch.setitem(sys.modules, "openai", fake_openai)
    monkeypatch.setattr(client.logger, "llm", lambda *args: None)
    tool_schema = [{"type": "function", "function": {"name": "get_faq"}}]
    result = client.chat(
        [{"role": "user", "content": "opening hours"}],
        kind="parse",
        session=_session(),
        tools=tool_schema,
    )
    assert request["response_format"] == {"type": "json_object"}
    assert request["tools"] == tool_schema
    assert result.tool_call.name == "get_faq"
    assert result.tool_call.args == {"query": "hours"}
    assert result.prompt_tokens == 21


def test_llm_client_retries_api_error_and_marks_estimated_usage(monkeypatch):
    """Retry one API failure and flag tiktoken-derived usage in recovery logs."""
    import sys

    from servicemate.config import CFG

    monkeypatch.setitem(CFG["app"], "fake", False)
    monkeypatch.setenv("MODEL_A_API_KEY", "test-token")
    attempts = []
    logs = []
    events = []
    response = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content='{"intents":[]}',
                                                           tool_calls=None))],
        usage=None,
    )

    class FakeAPIError(Exception):
        """SDK error used to exercise the retry path."""

    class FakeOpenAI:
        """SDK double that fails once, then returns a response without usage."""

        def __init__(self, **kwargs):
            def create(**options):
                attempts.append(options)
                if len(attempts) == 1:
                    raise FakeAPIError("temporary")
                return response

            self.chat = SimpleNamespace(completions=SimpleNamespace(create=create))

    fake_openai = ModuleType("openai")
    fake_openai.APIError = FakeAPIError
    fake_openai.OpenAI = FakeOpenAI
    monkeypatch.setitem(sys.modules, "openai", fake_openai)
    monkeypatch.setattr(client.logger, "llm", lambda *args: logs.append(args))
    monkeypatch.setattr(client.logger, "event", lambda *args, **kwargs: events.append(kwargs))
    result = client.chat(
        [{"role": "user", "content": "extract intents"}],
        kind="parse",
        session=_session(),
    )
    assert len(attempts) == 2
    assert len(logs) == 2
    assert all(event["est"] is True for event in events)
    assert result.prompt_tokens > 0
    assert result.completion_tokens > 0


def test_cost_estimator_rejects_non_object_jsonl_entries(tmp_path):
    """Reject valid JSON scalars/arrays before treating them as log records."""
    import pytest

    from scripts.cost_estimate import _read_logs

    log = tmp_path / "run.jsonl"
    log.write_text("null\n", encoding="utf-8")
    with pytest.raises(ValueError, match="expected a JSON object"):
        _read_logs([log])


def test_cost_estimator_counts_conversations_by_session():
    """Count separate sessions under one case as separate conversations."""
    from scripts.cost_estimate import _experiment_totals

    totals = _experiment_totals([
        {"event": "llm", "exp": "fewshot", "case": "C-NLU-01", "session": "S1",
         "in_tok": 10, "out_tok": 0, "ms": 100},
        {"event": "llm", "exp": "fewshot", "case": "C-NLU-01", "session": "S2",
         "in_tok": 30, "out_tok": 0, "ms": 100},
    ])
    assert totals["fewshot"]["conversations"] == 2
    assert totals["fewshot"]["tokens_per_conversation"] == 20


def test_cost_estimator_rejects_non_finite_numbers():
    """Reject NaN and infinite cost assumptions instead of propagating them."""
    import argparse
    import pytest

    from scripts.cost_estimate import _positive_number

    assert _positive_number("0.5") == 0.5
    for value in ("nan", "inf", "-inf"):
        with pytest.raises(argparse.ArgumentTypeError, match="finite"):
            _positive_number(value)


def test_fake_parse_handles_a_message_with_no_known_intent():
    """A greeting becomes out_of_scope without crashing the intent ordering."""
    assert fake._parse_answer("hello there") == {"intents": [{"type": "out_of_scope"}]}


def test_both_my_pets_becomes_one_booking_per_pet(monkeypatch):
    """A booking for "both my pets" with no pet from the model is split per customer pet."""
    monkeypatch.setattr(
        "servicemate.nlu.parse.client.chat",
        lambda messages, **kwargs: LLMResponse(
            '{"intents":[{"type":"book","service":"bath","date":"2026-12-15","time":"09:00"}],'
            '"missing":["pet"]}', None, 10, 5, 1),
    )
    monkeypatch.setattr("servicemate.nlu.parse.logger.event", lambda *args, **kwargs: None)
    state = SessionState(slots={"pets": [{"pet_id": "P002", "name": "Coco"},
                                         {"pet_id": "P003", "name": "Milo"}]})
    parsed = parse("Book a bath for both my pets on Dec 15 at 9am", state, _session())
    assert [(i.type, i.pet, i.time) for i in parsed.intents] == [("book", "Coco", "09:00"),
                                                                 ("book", "Milo", "09:00")]
    assert parsed.missing == []


def test_eval_slot_match_accepts_yaml_dates_and_case_config_is_restored():
    """YAML dates compare equal to parsed ISO strings; a case's config applies only inside it."""
    from datetime import date as _date

    from servicemate.config import CFG
    from servicemate.core.models import Intent, Parsed
    from tests import run_eval

    parsed = Parsed([Intent("book", pet="Bruno", date="2026-12-21", time="10:00")])
    scores = run_eval._compare(parsed, {"slots": {"date": _date(2026, 12, 21), "time": "10:00"}})
    assert scores["slot_accuracy"] == 1.0
    before = CFG["agent"]["max_steps"]
    with run_eval._case_config({"config": {"agent.max_steps": 1}}):
        assert CFG["agent"]["max_steps"] == 1
    assert CFG["agent"]["max_steps"] == before
