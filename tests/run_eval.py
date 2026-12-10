"""Run YAML conversation cases and report per-turn and category metrics."""
from __future__ import annotations

import argparse
import csv
import json
import math
import tempfile
from contextlib import ExitStack, contextmanager
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

import yaml

from servicemate.agent import manager
from servicemate.config import CFG, apply_overrides, path
from servicemate.core import state_store
from servicemate.core.models import Session, SessionState
from servicemate.db import seed
from servicemate.llm import client
from servicemate.nlu import parse as parse_module
from servicemate.obs import logger
from servicemate.tools import gateway


def _case_files(location: Path, only: str | None) -> list[Path]:
    """Return selected YAML case files in stable order."""
    if location.is_file():
        files = [location]
    elif location.is_dir():
        files = sorted([*location.glob("*.yaml"), *location.glob("*.yml")])
    else:
        raise FileNotFoundError(f"case path does not exist: {location}")
    if only:
        files = [file for file in files if file.name == only]
    if not files:
        raise ValueError("no case files matched the requested selection")
    return files


def _load_cases(files: list[Path]) -> list[dict]:
    """Load case lists from YAML files."""
    cases = []
    for file in files:
        content = yaml.safe_load(file.read_text(encoding="utf-8")) or []
        if not isinstance(content, list):
            raise ValueError(f"{file} must contain a YAML list of cases")
        cases.extend(content)
    return cases


def _apply_faults(case: dict, baseline: dict) -> None:
    """Set reliability controls for a case and reset injected fault state."""
    reliability = CFG["reliability"]
    reliability.update(deepcopy(baseline))
    faults = case.get("faults", "off")
    if faults is False or faults in (None, "off"):
        reliability["fault_rate"] = 0
    elif faults is True or faults == "on":
        pass
    elif faults == "after_commit":
        reliability["fail_after_commit"] = True
    elif isinstance(faults, dict):
        if faults.get("after_commit"):
            reliability["fail_after_commit"] = True
    elif faults is not None:
        raise ValueError(f"unsupported faults value in case {case.get('id')}: {faults!r}")
    gateway.reset_faults()
    if isinstance(faults, dict) and faults.get("force"):
        forced = faults["force"]
        gateway.force_failures(forced["tool"], int(forced.get("fails", 1)))


def _intent_data(parsed) -> list[dict]:
    """Convert parsed intents to plain dictionaries."""
    return [
        {key: getattr(intent, key) for key in
         ("type", "pet", "service", "date", "time", "booking_ref", "fact", "query")}
        for intent in parsed.intents
    ]


def _compare(parsed, expected: dict) -> dict:
    """Compare parser output with a case turn's expected NLU fields."""
    actual_intents = _intent_data(parsed) if parsed else []
    actual_types = [item["type"] for item in actual_intents]
    expected_types = expected.get("intents")
    intent_accuracy = (
        float(actual_types == expected_types) if expected_types is not None else None
    )

    slots = expected.get("slots", {})
    slot_matches = 0
    for name, value in slots.items():
        actual = next((item.get(name) for item in actual_intents if item.get(name) is not None),
                      None)
        if actual is not None and str(actual) == str(value):   # YAML reads 2026-12-21 as a date
            slot_matches += 1
    slot_accuracy = slot_matches / len(slots) if slots else None

    expected_missing = set(expected.get("missing", []))
    actual_missing = set(parsed.missing) if parsed else set()
    true_positive = len(expected_missing & actual_missing)
    precision = true_positive / len(actual_missing) if actual_missing else (
        1.0 if not expected_missing else 0.0
    )
    recall = true_positive / len(expected_missing) if expected_missing else (
        1.0 if not actual_missing else 0.0
    )
    return {
        "intent_accuracy": intent_accuracy,
        "slot_accuracy": slot_accuracy,
        "missing_precision": precision,
        "missing_recall": recall,
        "intent_types": json.dumps(actual_types),
        "missing": json.dumps(sorted(actual_missing)),
        "parsed_slots": json.dumps(actual_intents, ensure_ascii=False),
    }


def _p95(values: list[int]) -> float | None:
    """Return nearest-rank p95 latency or None when no calls were made."""
    if not values:
        return None
    ordered = sorted(values)
    return float(ordered[math.ceil(0.95 * len(ordered)) - 1])


def _capture_runtime(session, state, text: str) -> tuple[str, object, list, list, list]:
    """Run one manager turn while collecting its parse, LLM responses, and events."""
    parsed_results = []
    llm_responses = []
    events = []
    original_parse = parse_module.parse
    original_chat = client.chat
    original_event = logger.event

    def captured_parse(*args, **kwargs):
        result = original_parse(*args, **kwargs)
        parsed_results.append(result)
        return result

    def captured_chat(*args, **kwargs):
        result = original_chat(*args, **kwargs)
        llm_responses.append((kwargs.get("kind"), result))
        return result

    def captured_event(*args, **kwargs):
        if len(args) > 1:
            events.append((args[1], kwargs.copy()))
        return original_event(*args, **kwargs)

    patches = [
        patch.object(parse_module, "parse", captured_parse),
        patch.object(client, "chat", captured_chat),
        patch.object(logger, "event", captured_event),
    ]
    for name, value in vars(manager).items():
        if value is original_parse:
            patches.append(patch.object(manager, name, captured_parse))
    with ExitStack() as stack:
        for item in patches:
            stack.enter_context(item)
        reply = manager.handle_turn(session, state, text)
    return reply, (parsed_results[-1] if parsed_results else None), llm_responses, events, state.turn_results


def _expected_tools_match(actual: list[str], expected: dict) -> bool | None:
    """Compare this turn's observed tool names with the expected sequence."""
    if "tools" not in expected:
        return None
    return actual == expected["tools"]


def _pending_matches(state: SessionState, expected: dict) -> bool | None:
    """Compare saved confirmation action to the expected pending tool."""
    if "pending" not in expected:
        return None
    pending = state.pending or {}
    actual = pending.get("tool") if isinstance(pending, dict) else None
    return actual == expected["pending"]


def _turn_result_row(case: dict, turn_number: int, reply: str, parsed, state: SessionState,
                     expected: dict, results: list, responses: list,
                     events: list) -> dict:
    """Build the measurable output row for one completed user turn."""
    observed_tools = [item.get("tool", "") for item in results]
    comparison = _compare(parsed, expected)
    parse_outputs = [response.text for kind, response in responses if kind == "parse"]
    valid_json = None
    if parse_outputs:
        try:
            json.loads(parse_outputs[0])
            valid_json = True
        except json.JSONDecodeError:
            valid_json = False
    recovery_stages = [fields.get("stage") for name, fields in events if name == "recovery"]
    fallback = bool(parsed and parsed.fallback_question) or "fallback" in recovery_stages
    latencies = [response.latency_ms for _, response in responses]
    return {
        "row_type": "turn",
        "case": case["id"],
        "category": case["category"],
        "turn": turn_number,
        **comparison,
        "valid_json_before_repair": valid_json,
        "repair_rate": float("repair" in recovery_stages),
        "fallback_rate": float(fallback),
        "tool_sequence": json.dumps(observed_tools),
        "tool_sequence_match": _expected_tools_match(observed_tools, expected),
        "pending_match": _pending_matches(state, expected),
        "reply": reply,
        "reply_match": (
            any(phrase.casefold() in reply.casefold() for phrase in expected["reply_any"])
            if "reply_any" in expected else None
        ),
        "end_state_match": None,
        "task_success": None,
        "llm_calls": len(responses),
        "input_tokens": sum(response.prompt_tokens for _, response in responses),
        "output_tokens": sum(response.completion_tokens for _, response in responses),
        "mean_latency_ms": sum(latencies) / len(latencies) if latencies else None,
        "p95_latency_ms": _p95(latencies),
    }


def _booking_count(session, state) -> int:
    """Count this customer's bookings through the public gateway, with fault injection off.

    Measurement must not depend on the unreliable back-end: a fresh SessionState ignores tools
    the case blocked, and the fault rate, after-commit fault and forced failures are switched
    off for this one call, then restored. `state` is kept for the callers' signature only."""
    reliability = CFG["reliability"]
    saved = deepcopy(reliability)
    try:
        reliability["fault_rate"] = 0
        reliability["fail_after_commit"] = False
        with patch.dict(gateway._forced, clear=True):          # pylint: disable=protected-access
            result = gateway.call("get_my_bookings", {"status": "all"}, session, SessionState())
    finally:
        reliability.clear()
        reliability.update(saved)
    if result.status != "ok":
        raise RuntimeError(f"could not measure end state: {result.status}")
    return len(result.data)


def _baseline_booking_count(session, state, reliability_baseline: dict) -> int:
    """Measure initial bookings without consuming a case's injected fault sequence."""
    reliability = CFG["reliability"]
    original_reliability = deepcopy(reliability)
    try:
        reliability.update(deepcopy(reliability_baseline))
        reliability["fault_rate"] = 0
        reliability["fail_after_commit"] = False
        gateway.reset_faults()
        return _booking_count(session, state)
    finally:
        reliability.update(original_reliability)
        gateway.reset_faults()


@contextmanager
def _case_config(case: dict):
    """Apply the case's `config: {key: value}` overrides (like --set) and restore them after."""
    overrides = case.get("config") or {}
    sections = {key.split(".")[0] for key in overrides}
    saved = {name: deepcopy(CFG.get(name)) for name in sections}
    try:
        apply_overrides([f"{key}={json.dumps(value)}" for key, value in overrides.items()])
        yield
    finally:
        for name, value in saved.items():
            if isinstance(value, dict) and isinstance(CFG.get(name), dict):
                CFG[name].clear()
                CFG[name].update(value)
            else:
                CFG[name] = value


def _run_case(case: dict, fault_baseline: dict, experiment: str) -> list[dict]:
    """Seed an isolated DB, run one YAML case, and return turn metric rows."""
    customer_id = str(case["customer"]).upper()
    session_specs = case.get("sessions") or [{
        "session_date": case["session_date"],
        "session_time": case.get("session_time", "10:00"),
        "turns": case.get("turns", []),
    }]
    baseline_bookings = None
    if "bookings_added" in case.get("end_state", {}):
        first_date = session_specs[0]["session_date"]
        first_time = session_specs[0].get("session_time", "10:00")
        initial_session = Session(
            id=f"EVAL-{case['id']}-1",
            customer_id=customer_id,
            customer_name="Evaluation customer",
            date=first_date,
            now=f"{first_date}T{first_time}",
            model=CFG["default_model"],
            exp=experiment,
            case=case["id"],
        )
        baseline_bookings = _baseline_booking_count(
            initial_session, SessionState(), fault_baseline
        )

    _apply_faults(case, fault_baseline)
    rows = []
    case_success = True
    last_session = None
    last_state = None
    turn_number = 0
    for session_number, session_spec in enumerate(session_specs, start=1):
        session_date = str(session_spec["session_date"])
        session_time = session_spec.get("session_time", "10:00")
        session = Session(
            id=f"EVAL-{case['id']}-{session_number}",
            customer_id=customer_id,
            customer_name="Evaluation customer",
            date=session_date,
            now=f"{session_date}T{session_time}",
            model=CFG["default_model"],
            exp=experiment,
            case=case["id"],
        )
        state = state_store.load_or_create(customer_id, session)   # as the CLI: resume a pending
        last_session, last_state = session, state
        for turn in session_spec.get("turns", []):
            turn_number += 1
            expected = turn.get("expect", {})
            reply, parsed, responses, events, results = _capture_runtime(
                session, state, turn["user"]
            )
            row = _turn_result_row(case, turn_number, reply, parsed, state, expected,
                                   results, responses, events)
            required_checks = [
                row["intent_accuracy"], row["slot_accuracy"], row["tool_sequence_match"],
                row["pending_match"], row["reply_match"],
            ]
            if any(value is not None and value < 1 for value in required_checks):
                case_success = False
            if row["missing_precision"] < 1 or row["missing_recall"] < 1:
                case_success = False
            rows.append(row)

    end_state_match = None
    if baseline_bookings is not None:
        end_state_match = (
            _booking_count(last_session, last_state) - baseline_bookings
            == case["end_state"]["bookings_added"]
        )
        case_success = case_success and end_state_match
    if rows:
        rows[-1]["end_state_match"] = end_state_match
        rows[-1]["task_success"] = float(case_success)
    return rows


def _category_rows(rows: list[dict]) -> list[dict]:
    """Summarize turn metrics by category, including hard NLU categories separately."""
    summaries = []
    metrics = (
        "intent_accuracy", "slot_accuracy", "missing_precision", "missing_recall",
        "valid_json_before_repair", "repair_rate", "fallback_rate", "tool_sequence_match",
        "end_state_match", "task_success", "llm_calls", "input_tokens", "output_tokens",
        "mean_latency_ms", "p95_latency_ms",
    )
    categories = sorted({row["category"] for row in rows})
    for category in categories:
        category_rows = [row for row in rows if row["category"] == category]
        summary = {"row_type": "category", "case": "", "category": category, "turn": ""}
        for metric in metrics:
            values = [row[metric] for row in category_rows if isinstance(row[metric], (int, float))]
            summary[metric] = sum(values) / len(values) if values else None
        summaries.append(summary)
    return summaries


def run(argv: list[str] | None = None) -> Path:
    """Execute selected cases and write a CSV report."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", type=Path, default=path("tests/cases"))
    parser.add_argument("--model", default=CFG["default_model"])
    parser.add_argument("--exp", default="dev")
    parser.add_argument("--set", dest="overrides", action="append", default=[])
    parser.add_argument("--only", help="run only this case YAML filename")
    args = parser.parse_args(argv)
    apply_overrides(args.overrides)
    CFG["default_model"] = args.model

    files = _case_files(args.cases, args.only)
    cases = _load_cases(files)
    original_db_path = CFG["app"]["db_path"]
    original_default_model = CFG["default_model"]
    original_reliability = deepcopy(CFG["reliability"])
    rows = []
    try:
        with tempfile.TemporaryDirectory(prefix="servicemate-eval-") as directory:
            CFG["app"]["db_path"] = str(Path(directory) / "eval.sqlite3")
            for case in cases:
                seed.reset()
                with _case_config(case):
                    rows.extend(_run_case(case, original_reliability, args.exp))
    finally:
        CFG["app"]["db_path"] = original_db_path
        CFG["default_model"] = original_default_model
        CFG["reliability"].update(original_reliability)

    for row in rows:
        row["experiment"] = args.exp
    category_rows = _category_rows(rows)
    report_dir = path(CFG["app"]["results_dir"])
    report_dir.mkdir(parents=True, exist_ok=True)
    report_path = report_dir / f"{args.exp}.csv"
    columns = [
        "row_type", "experiment", "case", "category", "turn", "intent_accuracy",
        "slot_accuracy", "missing_precision", "missing_recall", "valid_json_before_repair",
        "repair_rate", "fallback_rate", "tool_sequence", "tool_sequence_match",
        "pending_match", "reply_match", "end_state_match", "task_success", "intent_types",
        "missing", "parsed_slots", "reply", "llm_calls", "input_tokens", "output_tokens",
        "mean_latency_ms", "p95_latency_ms",
    ]
    with report_path.open("w", newline="", encoding="utf-8") as output:
        writer = csv.DictWriter(output, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
        for summary in category_rows:
            summary["experiment"] = args.exp
            writer.writerow(summary)
    print(f"Evaluated {len(rows)} turns across {len(cases)} cases.")
    print(f"Report: {report_path}")
    for summary in category_rows:
        print(f"{summary['category']}: intent={summary.get('intent_accuracy')} "
              f"slots={summary.get('slot_accuracy')} "
              f"missing-P/R={summary.get('missing_precision')}/"
              f"{summary.get('missing_recall')}")
    return report_path


if __name__ == "__main__":
    run()
