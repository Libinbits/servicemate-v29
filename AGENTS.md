# AGENTS.md — instructions for AI coding assistants

Read this whole file before writing any code in this repo. Then read the task file
for the member you are working for: `docs/tasks/A_libin_agent_core.md`,
`B_tools_gateway.md`, `C_llm_nlu_eval.md` or `D_memory_budget.md`.

---

## 1. What this project is

ServiceMate is a chat assistant for a **pet grooming centre** ("Pawfect Grooming").
It understands a customer's request, carries it out with tools that read and write a
small SQLite database (check slots, book, cancel), and remembers the customer across
visits.

- Course: BITS WILP Conversational AI (AIMLCZG521), Group Assignment 1, **Group 136,
  variant V29**: domain = pet grooming centre, special challenge = **4. Unreliable
  back-end** (tools fail about 20% of the time at random).
- Due: **Tue 8 Dec 2026**. The goal is to cover every rubric item with working code and
  evidence in the log, not to build a production app. Prefer simple, readable code.
- Team: A = Libin (lead, agent core), B = tools + gateway + DB, C = LLM + parsing +
  evaluation, D = memory + privacy + token budget.

## 2. Hard rules (never break these)

1. **Our own ReAct loop.** Never use a framework's automatic tool calling (LangChain
   agents, LlamaIndex agents, Agent Framework function invocation, OpenAI Assistants).
   `llm/client.py` returns the model's tool call; `agent/react.py` decides what happens.
2. **All data goes through the gateway.** No module except `tools/` and `db/` runs SQL on
   domain tables. Agent code calls `tools.gateway.call(...)` only.
3. **No write without confirmation.** `book_grooming` and `cancel_booking` are only ever
   executed from a saved `Pending` action after the customer says yes.
4. **Never claim success that did not happen.** A reply may say booked/cancelled only if a
   write tool returned `status == "ok"` in this turn. `agent/guard.py` enforces it.
5. **Log everything.** Every LLM call and every tool attempt writes one JSONL line through
   `obs.logger`. Report numbers are computed from this log. Never log raw phone numbers,
   addresses or customer names (use `memory.privacy.mask`).
6. **Dates come from the session.** Use `session.now` / `session.date`. Never call
   `datetime.now()` outside `cli.py`.
7. **No magic numbers.** Every tunable (fault rate, retries, budgets, rules, model names,
   temperatures) is read from `config.yaml` via `servicemate.config.CFG`.
8. **Synthetic data only. No real API keys in git.** Keys go in `.env` (git-ignored).
9. **Stay in your lane.** Only edit files owned by the member you are working for (table in
   section 5). If another owner's function must change, write the request in the PR
   description instead of editing their file. `core/models.py` changes only through a small
   PR reviewed by A.
10. **Stack:** Python 3.11, dataclasses + type hints, `sqlite3` (stdlib), `pytest`. Do not add
    new dependencies without asking the human. No web framework is needed (CLI app).
11. Keep functions small; docstring on every public function saying what it returns.

## 3. Business rules (the domain)

| Rule | Value (in `config.yaml` → `rules`) |
| --- | --- |
| Opening hours | 09:00–19:00, every day |
| Services | `bath` 45 min, `nail_trim` 30 min, `haircut` 60 min, `full_groom` 90 min |
| Slots | fixed rows per groomer per day, each 45 or 90 minutes long |
| Large dogs | can only be booked into 90-minute slots |
| Service must fit | service minutes ≤ slot minutes |
| Cancel cutoff | no cancel within 2 hours of the appointment (`session.now` based) |
| Active bookings | max 2 upcoming bookings per pet; no two bookings for one pet at the same time |
| Ownership | a customer can only see, book or cancel for their own pets and bookings |
| Past | no booking before `session.now` |

Out of scope (polite refusal, no tool calls): medical/vet advice, payments and refunds,
anything not about grooming, bookings, the centre, or the customer's own preferences.

## 4. How one message is handled (the turn flow)

`agent/manager.py::handle_turn` runs these steps for every customer message:

1. **Load** session state (`core/state_store.py`).
2. **Pending yes/no?** If a confirmation is waiting, this message is the answer
   (`agent/confirm.py`): yes → run the saved tool call with its saved idempotency key
   (or save the memory fact), then resume the loop; no → drop it; anything else → drop it
   and treat the message as new.
3. **Parse + validate** (`nlu/parse.py`, C): one LLM call → JSON (`Parsed`); code checks
   schema, converts dates relative to `session.date`, checks rules; one repair attempt,
   then a plain fallback question.
4. **Missing details?** Ask only for what is missing; keep known details in `state.slots`.
5. **Route** (`agent/router.py`, pure code): only out_of_scope → refuse; memory intents →
   memory; a single read-only intent → workflow; anything else (writes, 2+ asks) → ReAct.
6. **Act:** `templates.out_of_scope` | `memory.handler.handle` (D) | `agent/workflows.py`
   (one tool, fixed template) | `agent/react.py` (think → tool → observe; writes pause).
7. **Guard** (`agent/guard.py`): block false success claims and other customers' data.
8. **Finish:** update short-term memory (D), maybe ask "Shall I remember…?" (D), save
   state, log, return the reply.

## 5. Repo layout and owners

```text
servicemate-v29/
├─ README.md  AGENTS.md  CLAUDE.md                                         A
├─ requirements.txt  requirements.lock.txt  config.yaml  .env.example  .gitignore   A
├─ servicemate/
│  ├─ cli.py  config.py                                                  A
│  ├─ core/        models.py  interfaces.md  state_store.py              A
│  ├─ agent/       manager.py  confirm.py  router.py  templates.py
│  │               workflows.py  react.py  guard.py  baseline.py         A
│  ├─ obs/         logger.py                                             A
│  ├─ llm/         client.py  fake.py                                    C
│  ├─ nlu/         parse.py  validator.py  dates.py                      C
│  ├─ tools/       gateway.py  booking.py  catalog.py  rules.py  schemas.py   B
│  ├─ memory/      handler.py  long_term.py  short_term.py  privacy.py
│  │               usual.py  budget.py                                   D
│  └─ db/          connection.py  seed.py                                B
│     └─ schema/   01_domain.sql (B)  02_sessions.sql (A)  03_memory.sql (D)
├─ prompts/        parse_v1.md parse_v2.md agent_v1.md agent_v2.md repair.md   C
│                  memory_extract.md summarize.md                        D
├─ tests/
│  ├─ conftest.py  test_agent.py                                         A
│  ├─ test_gateway.py  test_tools.py                                     B
│  ├─ test_parse.py  run_eval.py                                         C
│  ├─ test_memory.py  run_sessions.py                                    D
│  └─ cases/  a_multistep.yaml (A) b_rules_failures.yaml (B) c_nlu.yaml (C) d_memory.yaml (D)
├─ scripts/        report_numbers.py (A)  cost_estimate.py (C)
├─ logs/           dev/ (ignored)  final/run.jsonl (committed, never edited)
├─ results/        dev/ (ignored)  final/ (committed)
└─ docs/           tasks/  architecture.png  screenshots/  report/
```

Every folder under `servicemate/` has an empty `__init__.py`.

## 6. Contracts (shared by everyone)

Data classes live in `servicemate/core/models.py`. Do not redefine them elsewhere.

| Function | Owner | Returns |
| --- | --- | --- |
| `llm.client.chat(messages, *, kind, session, tools=None) -> LLMResponse` | C | text or one tool call, tokens, latency |
| `nlu.parse.parse(text, state, session) -> Parsed` | C | intents, missing, fallback question |
| `tools.gateway.call(tool, args, session, state, idem_key=None) -> Result` | B | ok / refused / unavailable / error |
| `tools.schemas.for_llm(exclude: list[str]) -> list[dict]` | B | OpenAI-style tool schemas |
| `memory.budget.build(kind, state, session, text=None) -> list[dict]` | D | chat messages within budget |
| `memory.handler.handle(parsed, state, session) -> str` | D | reply for memory intents |
| `memory.long_term.offer_new_facts(state, session) -> str \| None` | D | "Shall I remember…?" or None |
| `memory.long_term.save(customer_id, facts, session) -> None` | D | upsert |
| `memory.long_term.forget(customer_id, key) -> int` | D | rows removed everywhere |
| `memory.long_term.recall(customer_id, query, k=5) -> list[dict]` | D | ranked facts |
| `memory.long_term.list_all(customer_id) -> list[dict]` | D | every stored fact |
| `memory.short_term.add_turn(state, user, assistant) -> None` | D | updates `state.history` / `state.summary` |
| `memory.usual.usual_booking(customer_id) -> dict \| None` | D | saved service, groomer, time |
| `memory.privacy.mask(text) -> str` | D | text safe for logs |
| `obs.logger.llm(...) / tool(...) / event(name, **fields)` | A | writes one JSONL line |
| `core.state_store.load_or_create(customer_id, session) / save(session, state)` | A | `SessionState` |

### Tools (B implements, gateway exposes)

`customer_id` and `idem_key` are injected by the gateway, never chosen by the LLM.

| Tool | Writes? | LLM-visible args | `data` on success |
| --- | --- | --- | --- |
| `get_faq` | no | `query: str` | `{"question", "answer"}` best match |
| `get_my_pets` | no | — | `[{"pet_id", "name", "species", "size"}]` |
| `check_slots` | no | `date: YYYY-MM-DD`, `service`, `pet_id`, `time: HH:MM` optional | `{"requested_free": bool, "free": [{"slot_id", "groomer", "start", "minutes"}]}` (max 5, nearest first) |
| `get_my_bookings` | no | `status: "upcoming" \| "all"` | `[{"booking_ref", "pet", "service", "date", "start", "groomer", "status"}]` |
| `book_grooming` | **yes** | `pet_id`, `slot_id`, `service` | `{"booking_ref", "pet", "service", "date", "start", "groomer"}` |
| `cancel_booking` | **yes** | `booking_ref` | `{"booking_ref", "status": "cancelled"}` |

### Log line (one JSON object per line, `obs/logger.py`)

```json
{"ts": "2026-12-07T10:15:02", "exp": "final", "case": "A-MULTI-02", "session": "S17",
 "cust": "h:3f9a", "date": "2026-12-01", "turn": 3, "event": "llm",
 "kind": "parse", "model": "A", "prompt": "parse_v2", "in_tok": 812, "out_tok": 64, "ms": 930}
```

`event` is one of `llm | tool | route | guard | budget_cut | recovery | memory | turn`.
Tool lines add `tool, attempt, status, error`. Customer IDs are hashed (`h:` + 4 hex).

## 7. CLI behaviour (`servicemate/cli.py`)

```text
$ python -m servicemate.cli
Customer ID: 10                    # accepts 10, C10, C-10, c010 -> C010
Session date [2026-12-05]:         # Enter = today; tests type a date
ServiceMate: Welcome back! You were booking a full groom for Bruno on Mon 21 Dec at
2:00 pm. Shall I confirm it? (yes/no)
You: ...
You: exit
```

- Flags for scripts: `--customer 10 --date 2026-12-15 --time 10:00 --model A --fake
  --exp NAME --set key=value` (repeatable). Without flags the CLI prompts.
- `session.now` = date + `--time`, or the current clock time if the date is today, else 10:00.
- On start, if this customer's latest session has an unfinished `pending`, resume that
  session; otherwise create a new one. There is no `--session` flag.
- Greeting: first visit → what ServiceMate can do; returning → use saved facts.

## 8. Test cases (`tests/cases/*.yaml`)

```yaml
- id: A-MULTI-02
  category: multi_step   # simple | missing_details | multi_ask | out_of_scope | multi_step
                         # | business_rule | failure | returning_customer
  customer: C001
  session_date: 2026-12-01
  session_time: "10:00"
  faults: off            # off | on | {force: {tool: check_slots, fails: 3}} | after_commit
  turns:
    - user: "Book a full groom for Bruno on Dec 21 at 10am"
      expect:
        intents: [book]
        slots: {pet: Bruno, service: full_groom, date: 2026-12-21, time: "10:00"}
        tools: [check_slots]
        reply_any: ["11:30", "2:00", "4:00"]
    - user: "2 pm works"
      expect: {pending: book_grooming}
    - user: "yes"
      expect: {tools: [book_grooming], reply_any: ["booked"]}
  end_state:
    bookings_added: 1
```

Returning-customer cases use `sessions:` (a list, each with `session_date` and `turns`) and may
check `memory_has` / `memory_absent`. Counts: A 6, B 11, C 19, D 6 = 42.

## 9. Git workflow

- Branch per area: `feat/a-react`, `feat/b-gateway`, `feat/c-nlu`, `feat/d-memory`.
- Commit messages: `<letter>: <what> (#issue)`, e.g. `B: gateway stops after 3 failures (#14)`.
- Before a PR: `pytest -q` passes and `python -m servicemate.cli --fake --customer 1
  --date 2026-12-01` still runs.
- Reviewers: A reviews B, B reviews C, C reviews D, D reviews A. Merge with "Rebase and
  merge" or a merge commit, **never squash**.
- Code freeze Sun 6 Dec 23:00. Final log frozen Mon 7 Dec 18:00.

## 10. Definition of done (for any task)

- Real implementation replaces the `# STUB` marker.
- Unit tests for the module pass; the CLI still runs with `--fake` and with a real model.
- Every LLM/tool call made by the module appears in the log.
- Settings come from `config.yaml`.
- The owner can explain the code in 3 minutes (Task 8 video).
