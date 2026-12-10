"""Build Appendix A (test plan table) from tests/cases/*.yaml and a run_eval results CSV."""
import csv, glob, sys, yaml

results_csv = sys.argv[1] if len(sys.argv) > 1 else "results/final/final.csv"
CHECKS = ("tool_sequence_match", "pending_match", "end_state_match")

# per-case pass/fail: every non-empty check (tools, pending, end state) must be True
status = {}
try:
    for r in csv.DictReader(open(results_csv)):
        case = r.get("case")
        if not case or r.get("row_type") != "turn":
            continue
        vals = [r[c] for c in CHECKS if r.get(c) not in ("", "None", None)]
        ok = all(v == "True" for v in vals)
        status[case] = status.get(case, True) and ok
except FileNotFoundError:
    print(f"(no results file {results_csv}; Final result will say 'not run')", file=sys.stderr)

def turns_of(case):
    if "turns" in case:
        return case["turns"]
    return [t for s in case.get("sessions", []) for t in s.get("turns", [])]

rows = []
for path in sorted(glob.glob("tests/cases/*.yaml")):
    for case in yaml.safe_load(open(path)) or []:
        turns = turns_of(case)
        msg = (turns[0].get("user", "") if turns else "")[:70]
        tools = []
        for t in turns:
            for tool in (t.get("expect") or {}).get("tools", []) or []:
                if tool not in tools:
                    tools.append(tool)
        end = case.get("end_state") or {}
        expected = ", ".join(tools) or "no tools"
        if end:
            expected += " · end state: " + ", ".join(f"{k}={v}" for k, v in end.items() if not isinstance(v, dict))
        cid = case.get("id", "")
        result = "pass" if status.get(cid) is True else "fail" if cid in status else "not run"
        rows.append([cid, case.get("category", ""), msg, expected, result])

with open("results/final/appendix_a.csv", "w", newline="") as f:
    w = csv.writer(f)
    w.writerow(["Id", "Category", "Message", "Expected", "Final result"])
    w.writerows(rows)

passed = sum(r[4] == "pass" for r in rows)
print(f"{len(rows)} cases written to results/final/appendix_a.csv · pass {passed} / {len(rows)}")