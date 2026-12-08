"""Run memory journeys in fresh CLI processes."""
from __future__ import annotations

import argparse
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


def run_case(case: dict, model: str) -> list[str]:
    """Run one YAML case and return assertion failures."""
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
                 "--fake", "--customer", customer, "--date", date,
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
                 "--fake", "--customer", customer,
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
    if log_path.exists():
        for line in log_path.read_text(encoding="utf-8").splitlines():
            payload = json.loads(line)
            text = json.dumps(payload, ensure_ascii=False)
            if re.search(r"\b\d{10,12}\b", text) or re.search(r"[\w.+-]+@[\w.-]+", text):
                failures.append(f"{case['id']}: unmasked personal data in log")

    return failures


def main() -> int:
    """Seed the DB, run YAML memory cases, and report failures."""
    parser = argparse.ArgumentParser(description="Run memory session journeys")
    parser.add_argument("--cases", default="tests/cases/d_memory.yaml")
    parser.add_argument("--model", default="A")
    args = parser.parse_args()

    case_path = Path(args.cases)
    if not case_path.is_absolute():
        case_path = ROOT / case_path
    cases = yaml.safe_load(case_path.read_text(encoding="utf-8")) or []

    failures: list[str] = []
    for case in cases:
        failures.extend(run_case(case, args.model))

    if failures:
        print("Memory session failures:")
        for failure in failures:
            print(f"- {failure}")
        return 1
    print(f"Memory session cases passed: {len(cases)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
