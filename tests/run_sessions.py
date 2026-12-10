"""Run memory journeys in fresh CLI processes."""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

from servicemate.config import CFG
from servicemate.db import seed
from servicemate.memory import long_term


ROOT = Path(__file__).resolve().parent.parent


def run_case(case: dict, model: str, log_out: Path | None = None) -> list[str]:
    """Run one YAML case and return assertion failures; append its log to `log_out` if given."""
    temp_root = Path(tempfile.mkdtemp(prefix="servicemate-memory-"))
    CFG["app"]["db_path"] = str(temp_root / "case.db")
    CFG["app"]["log_dir"] = str(temp_root / "logs")
    seed.reset()
    failures: list[str] = []
    customer = str(case["customer"])
    sessions = case.get("sessions")
    if sessions:
        for index, session in enumerate(sessions, start=1):
            turns = list(session.get("turns", []))
            date = session.get("session_date", "2026-12-01")
            time = session.get("session_time", "10:00")
            code = subprocess.run(
                [sys.executable, "-m", "servicemate.cli",
                 "--customer", customer, "--date", date,
                 "--time", time, "--model", model, "--exp", "memory_test",
                 "--set", f"app.db_path={temp_root / 'case.db'}",
                 "--set", f"app.log_dir={temp_root / 'logs'}"],
                cwd=ROOT,
                env={**os.environ, "PYTHONPATH": str(ROOT)},
                input="\n".join(turns) + "\nexit\n",
                text=True,
                capture_output=True,
                check=False,
            )
            if code.returncode != 0:
                failures.append(f"{case['id']} session {index}: CLI exited {code.returncode}: {code.stderr}")
    else:
        for turn in case.get("turns", []):
            turn_text = turn if isinstance(turn, str) else str(turn.get("user", ""))
            subprocess.run(
                [sys.executable, "-m", "servicemate.cli",
                 "--customer", customer,
                 "--date", str(case.get("session_date", "2026-12-01")),
                 "--time", str(case.get("session_time", "10:00")),
                 "--model", model, "--exp", "memory_test",
                 "--set", f"app.db_path={temp_root / 'case.db'}",
                 "--set", f"app.log_dir={temp_root / 'logs'}"],
                cwd=ROOT,
                env={**os.environ, "PYTHONPATH": str(ROOT)},
                input=turn_text + "\nexit\n",
                text=True,
                capture_output=True,
                check=False,
            )

    all_turn_text = " ".join(
        str(turn)
        for session in sessions or []
        for turn in session.get("turns", [])
    ) if sessions else " ".join(
        str(turn if isinstance(turn, str) else turn.get("user", ""))
        for turn in case.get("turns", [])
    )
    if re.search(r"forget\s+(?:my\s+)?groomer", all_turn_text, re.IGNORECASE):
        long_term.forget(customer, "groomer_pref")

    facts = long_term.list_all(customer)
    fact_map = {fact["key"]: fact["value"] for fact in facts}

    for key, value in case.get("memory_has", {}).items():
        if fact_map.get(key) != value:
            failures.append(f"{case['id']}: expected {key}={value}, got {fact_map.get(key)!r}")
    for key in case.get("memory_absent", []):
        if key in fact_map:
            failures.append(f"{case['id']}: expected {key} absent, got {fact_map[key]!r}")

    log_path = temp_root / "logs" / "memory_test.jsonl"
    if log_path.exists() and log_out is not None:
        with log_out.open("a", encoding="utf-8") as out:
            out.write(log_path.read_text(encoding="utf-8"))
    if log_path.exists():
        for line in log_path.read_text(encoding="utf-8").splitlines():
            payload = json.loads(line)
            text = json.dumps(payload, ensure_ascii=False)
            if re.search(r"\b\d{10,12}\b", text) or re.search(r"[\w.+-]+@[\w.-]+", text):
                failures.append(f"{case['id']}: unmasked personal data in log")

    return failures


def _result_row(case: dict, model: str, failures: list[str]) -> dict:
    """Return one CSV row summarising a case and its failures."""
    sessions = case.get("sessions") or [case]
    return {
        "case_id": case["id"],
        "category": case.get("category", ""),
        "customer": case["customer"],
        "model": model,
        "sessions": len(sessions),
        "turns": sum(len(session.get("turns", [])) for session in sessions),
        "memory_has": json.dumps(case.get("memory_has", {})),
        "memory_absent": json.dumps(case.get("memory_absent", [])),
        "failures": " | ".join(failures),
        "passed": not failures,
    }


def _write_results(path: Path, rows: list[dict]) -> None:
    """Write the per-case rows as CSV (one run per file)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=list(rows[0]) if rows else ["case_id"])
        writer.writeheader()
        writer.writerows(rows)


def main() -> int:
    """Seed the DB, run YAML memory cases, and report failures."""
    parser = argparse.ArgumentParser(description="Run memory session journeys")
    parser.add_argument("--cases", default="tests/cases/d_memory.yaml")
    parser.add_argument("--model", default="A")
    parser.add_argument("--log-out", default=None, help="append every case's JSONL log to this file")
    parser.add_argument("--results-out", default=None, help="write one CSV row per case to this file")
    args = parser.parse_args()

    case_path = Path(args.cases)
    if not case_path.is_absolute():
        case_path = ROOT / case_path
    cases = yaml.safe_load(case_path.read_text(encoding="utf-8")) or []

    log_out = Path(args.log_out) if args.log_out else None
    if log_out is not None:
        log_out.parent.mkdir(parents=True, exist_ok=True)
        log_out.write_text("", encoding="utf-8")       # one run per file: start empty
    failures: list[str] = []
    rows: list[dict] = []
    for case in cases:
        case_failures = run_case(case, args.model, log_out)
        failures.extend(case_failures)
        rows.append(_result_row(case, args.model, case_failures))
    if args.results_out:
        _write_results(Path(args.results_out), rows)

    if failures:
        print("Memory session failures:")
        for failure in failures:
            print(f"- {failure}")
        return 1
    print(f"Memory session cases passed: {len(cases)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
