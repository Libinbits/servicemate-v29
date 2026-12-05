# Task file — A: Libin (team lead) — agent core

Read `AGENTS.md` first. This file says what A builds, in order, and when it is done.

**You own:** repo setup, `cli.py`, `config.py`, `core/`, `agent/`, `obs/`,
`db/schema/02_sessions.sql`, `tests/conftest.py`, `tests/test_agent.py`,
`tests/cases/a_multistep.yaml`, `scripts/report_numbers.py`, `README.md`, `AGENTS.md`.

**Rubric you carry:** Task 1 (design), 3(b) ReAct loop, 3(c) baseline comparison,
3(d) restart, 4(a) conversation state, 7(c) evidence "confirmation before a change",
plus integration, tag and submission.

**You review:** B's PRs.

---

## Step 0 — Scaffold (Sat 5 Dec, before teammates start)

Goal: every file in `AGENTS.md` section 5 exists, and
`python -m servicemate.cli --fake --customer 1 --date 2026-12-01` runs a full
booking conversation on stubs.

0.1 Create the GitHub repo `servicemate-v29` (private), add the 3 teammates, protect `main`
    (1 approving review, no direct pushes).

0.2 Commit the files already written: `README.md`, `AGENTS.md`, `CLAUDE.md`, `config.yaml`,
    `requirements.txt`, `.env.example`, `.gitignore`, `servicemate/core/models.py`,
    `docs/tasks/*.md`.

0.3 Create **every** other file in the tree. For files owned by B, C and D, write a **stub**:

- the exact function signatures from `AGENTS.md` section 6,
- canned behaviour that is just enough for the pipeline to run,
- this header on line 1: `# STUB — owner: <B|C|D> — replace with the real implementation`.

Do not write their real logic (Task 8 marks each person on their own commits).

| Stub | Canned behaviour |
| --- | --- |
| `llm/client.py` + `llm/fake.py` (C) | `chat(kind="parse")` returns a fixed `Parsed`-shaped JSON for a few patterns ("book" → book intent with pet Bruno; "yes"; "my bookings"); `kind="agent"` returns a `check_slots` tool call on the first step, then `book_grooming`, then a final text. Always returns an `LLMResponse` with fake token counts. |
| `nlu/parse.py` (C) | calls `llm.client.chat`, `json.loads`, builds `Parsed`. No validation yet. |
| `tools/gateway.py` (B) | dispatches to the tool functions, no faults, returns `Result("ok", ...)`. |
| `tools/booking.py`, `catalog.py` (B) | return hard-coded data (2 free slots, 1 pet "Bruno" large dog, 1 FAQ answer). `book_grooming` returns `{"booking_ref": "B9999", ...}`. |
| `tools/schemas.py` (B) | real JSON schemas for the 6 tools (needed by the loop). |
| `db/seed.py`, `connection.py`, `01_domain.sql` (B) | `connection.get()` opens SQLite at `CFG["app"]["db_path"]`; `seed --reset` runs every `schema/*.sql` in order and inserts customer C001 "Asha" with pet Bruno. |
| `memory/*` (D) | `budget.build` returns `[system, history..., user]` with no cutting; `short_term.add_turn` appends to `state.history`; `long_term.*` return empty / no-op; `offer_new_facts` returns None; `handler.handle` returns "Memory isn't ready yet."; `privacy.mask` returns the text unchanged; `usual.usual_booking` returns None. |
| `db/schema/03_memory.sql` (D) | `CREATE TABLE IF NOT EXISTS memory_facts (customer_id TEXT, key TEXT, value TEXT, PRIMARY KEY (customer_id, key));` |
| `prompts/*.md` (C, D) | one-line placeholders. |
| `tests/run_eval.py` (C), `run_sessions.py` (D), `scripts/cost_estimate.py` (C) | `print("not implemented yet")`. |

0.4 Write your own real code for: `config.py`, `cli.py`, `core/state_store.py`,
    `db/schema/02_sessions.sql`, `obs/logger.py`, `agent/manager.py`, `agent/router.py`,
    `agent/templates.py`, `agent/confirm.py` (Steps 1–3 below), so the stub run goes through
    the real pipeline.

0.5 Run it, check `logs/dev/*.jsonl` has a line per LLM and tool call, push, open one GitHub
    issue per task in every task file, post the onboarding commands in the team chat.

---

## Step 1 — Config, CLI, state, logger (Sat)

**`servicemate/config.py`**
- `CFG`: dict loaded from `config.yaml`, then `.env` (python-dotenv).
- `apply_overrides(pairs: list[str])`: `"agent.max_steps=4"` → nested set; parse ints, floats,
  bools, lists (`yaml.safe_load` on the value).
- `config_hash() -> str`: short hash of the effective config, written on every log line.

**`servicemate/cli.py`**
- argparse: `--customer --date --time --model --fake --exp --set (append)`.
- Prompt for anything not given: `Customer ID:` (normalise `10`, `C10`, `C-10`, `c010` → `C010`;
  reject unknown IDs with a friendly message), `Session date [today]:`.
- Build `Session` (id = new `S<n>`; `now` = date + `--time`, or clock time if date is today,
  else `10:00`).
- `state_store.load_or_create(customer_id, session)`: if the latest session for this customer has
  a `pending`, reuse that session id and state; else a fresh `SessionState`.
- Greeting from `templates.greeting(...)`: first visit / returning (D's facts) / resume pending.
- Loop: read input → `manager.handle_turn(session, state, text)` → print → until `exit`.

**`db/schema/02_sessions.sql`**
```sql
CREATE TABLE IF NOT EXISTS sessions (
  session_id   TEXT PRIMARY KEY,
  customer_id  TEXT NOT NULL,
  session_date TEXT NOT NULL,
  started_at   TEXT NOT NULL,
  updated_at   TEXT NOT NULL,
  state_json   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sessions_customer ON sessions(customer_id, updated_at);
```

**`core/state_store.py`**: `load_or_create`, `save(session, state)` (json.dumps of
`state.to_dict()`, upsert, `updated_at`), `latest_for(customer_id)`.

**`obs/logger.py`**
- One file per run: `<log_dir>/<exp>.jsonl` (final run → `logs/final/run.jsonl`).
- `llm(session, kind, prompt, model, in_tok, out_tok, ms)`,
  `tool(session, tool, attempt, status, error=None)`, `event(session, name, **fields)`.
- Every line gets `ts, exp, case, session, cust (hashed), date, turn, config_hash`.
- Run any free text through `memory.privacy.mask` before writing.

Done when: `--fake` run works, a restart as the same customer with a pending action resumes it,
and the log shows every call.

## Step 2 — Manager, router, templates (Sat)

**`agent/manager.py`**: `handle_turn(session, state, text) -> str` exactly as `AGENTS.md`
section 4. Reset `state.turn_results`, increment `state.turn`. Save state after each step.
`finish()` calls `short_term.add_turn`, `long_term.offer_new_facts` (append its question and set
`state.pending` to a `save_memory` Pending), `state_store.save`, `logger.event("turn")`.

**`agent/router.py`**: pure function `route(parsed) -> "refuse" | "memory" | "workflow" | "react"`.
- only `out_of_scope` → refuse; all intents in memory set → memory;
  one intent in `{faq, view_bookings, check_slots}` and `CFG.agent.fast_path` → workflow;
  else react. Log `event("route", path=...)`.

**`agent/templates.py`**: `greeting`, `out_of_scope`, `ask_for(missing)` ("Which date and time
would you like?"), `confirm_question(pending)` ("Please confirm: full groom for Bruno, Mon 21 Dec,
2:00–3:30 pm. Yes or no?"), `nothing_changed()`.

## Step 3 — Confirmation (Sat)

**`agent/confirm.py`**: `handle(state, text, session) -> str | None`.
- `yes_no(text)`: rules for yes/no words; return None if neither.
- None → clear pending, return None (manager treats the message as new).
- no → clear pending, `templates.nothing_changed()`.
- yes + `save_memory` → `long_term.save(...)`, "Done, I'll remember that."
- yes + `tool` → `gateway.call(p.tool, p.args, session, state, idem_key=p.idem_key)`, append the
  result to `state.scratchpad` and `state.turn_results`, clear pending, then
  `react.run(Parsed([]), state, session)` to let the loop finish (or start the next queued goal).
- A "yes" with nothing pending never reaches here (manager checks `state.pending` first).

**G1 (Sat night):** one real booking end to end with model A and B's real tools, logged.

## Step 4 — Workflows (Sun)

**`agent/workflows.py`**: `run(parsed, state, session) -> str` for one read-only intent.
- `faq` → `gateway.call("get_faq", {"query": ...})`; `view_bookings` → `get_my_bookings`;
  `check_slots` → `check_slots`. Fill a template from `result.data`. No LLM call.
- `status == "unavailable"` → "I can't fetch that right now — please try again in a few minutes."

## Step 5 — ReAct loop (Sun) — the core of Task 3(b)

**`agent/react.py`**: `run(parsed, state, session) -> str`.
```text
add parsed.intents to state.goals
for step in range(CFG.agent.max_steps):
    messages = budget.build("agent", state, session)
    resp = llm.chat(messages, kind="agent", session=session,
                    tools=schemas.for_llm(exclude=state.blocked_tools))
    if no tool call: pop the finished goal; if more goals remain, continue; else return resp.text
    if same (name, args) as the previous call: return templates.nothing_changed()  # stop rule
    if name in WRITE_TOOLS:
        state.pending = Pending(kind="tool", tool, args, idem_key=uuid4().hex, summary=...)
        save state; return templates.confirm_question(...)
    result = gateway.call(name, args, session, state)
    append {"call": ..., "result": ...} to state.scratchpad and state.turn_results
    log event("react_step", step, tool, status)
    save state                                           # restart can continue from here
return templates.nothing_changed()                       # max steps reached
```
- `unavailable` results: the gateway has already added the tool to `state.blocked_tools`; the
  next step's tool list excludes it, so the LLM must plan around it.
- `book_usual` intent: call `memory.usual.usual_booking(customer_id)` and put its fields into
  `state.slots` before the loop.
- Clear `state.scratchpad` when a task finishes (all goals done).

## Step 6 — Guard (Sun)

**`agent/guard.py`**: `check(reply, state) -> str`.
- Success words (`booked|confirmed|cancelled|reserved`) without a negation
  (`not|nothing|wasn't|couldn't|unable`) and no write `Result` with `status == "ok"` this turn →
  replace with `templates.nothing_changed()` and `event("guard", action="blocked_false_success")`.
- Any `B\d{4}` booking ref or pet name in the reply that does not belong to this customer → replace
  with "Sorry, I can only share details of your own bookings."

## Step 7 — Baseline for 3(c) (Sun)

**`agent/baseline.py`**: `run(parsed, state, session) -> str`. A fixed script with no reasoning:
for `book` → `check_slots` → if the requested time is free, pause for confirm → `book_grooming`;
if not free, reply "That time isn't available" (no alternatives); for `cancel` →
`get_my_bookings` → `cancel_booking`. No adaptation on errors.
Switch via `--set agent.mode=baseline` (add `mode: react` under `agent` in config).

## Step 8 — Tests and cases (Sun)

- `tests/conftest.py`: fixture that seeds a temp DB per test and sets `--fake`.
- `tests/test_agent.py`: router paths; yes/no/topic-change in confirm; loop pauses on a write;
  identical-call stop rule; guard blocks a false "booked"; restart resumes pending.
- `tests/cases/a_multistep.yaml`: 6 multi-step cases with expected end state (booking with slot
  taken, cancel then rebook, book after asking for missing time, two pets, max-steps stop,
  resume after restart).

## Step 9 — Monday: experiments, final run

- 3(c): `run_eval` on `a_multistep.yaml` + multi-ask cases with `agent.mode=react` vs `baseline`.
  Report task success, end-state match, steps, tokens; explain one case each way.
- 1(d): pick 2 requests (one multi-step) and print the lifecycle from the log:
  understand → plan → act → observe → respond, with tokens per step.
- Final seeded run of everything into `logs/final/`, frozen by 18:00.
- `scripts/report_numbers.py`: reads a log, prints every table the report needs (per experiment:
  accuracy columns from results CSVs, tokens, latency, retries, guard blocks, budget cuts).
- Evidence screenshot: confirmation before a change.

## Step 10 — Tuesday: submission

Page 1 (variant calculation with all four BITS IDs, GitHub + video links), Task 1 sections,
architecture diagram, contribution matrix (BITS ID, part, files, commit/PR links, video
timestamps), edit to 10 pages, tag `assignment-1`, ZIP `<BITS_ID>_V29_MP1.zip`, upload.

## Video share (about 3.5 min)

Show your commits/PRs; explain one design decision (e.g. why writes pause in the loop and run
from saved state with a saved idempotency key); run the restart demo; describe one problem you
solved.
