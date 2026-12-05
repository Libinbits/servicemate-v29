# Task file — C: LLM client, parsing and evaluation

Read `AGENTS.md` first. This file says what C builds, in order, and when it is done.

**You own:** `servicemate/llm/` (`client.py`, `fake.py`), `servicemate/nlu/` (`parse.py`,
`validator.py`, `dates.py`), `prompts/parse_v1.md`, `parse_v2.md`, `agent_v1.md`,
`agent_v2.md`, `repair.md`, `tests/run_eval.py`, `tests/test_parse.py`,
`tests/cases/c_nlu.yaml`, `scripts/cost_estimate.py`.

**Rubric you carry:** Task 2 (2a prompt improvement, 2b structured output + two prompting
approaches, 2c checking + recovery, 2d generation settings), Task 5 (5a model comparison,
5b optimisation, 5c monthly cost).

**You review:** D's PRs.

Start: replace the `# STUB — owner: C` files on branch `feat/c-nlu`.

---

## Step 1 — LLM client (Sat)

**`llm/client.py`**: `chat(messages, *, kind, session, tools=None) -> LLMResponse`
- Model settings from `CFG["models"][session.model]` (OpenAI-compatible `base_url`, `model`,
  key from env). Generation settings from `CFG["generation"][kind]`.
- `json: true` → request JSON output (`response_format={"type": "json_object"}`; Ollama's
  OpenAI endpoint supports it).
- `tools` given → pass them; return the **first** tool call as `ToolCall(name, args, call_id)`
  and do **not** execute anything (the agent loop does that).
- Measure latency; take token counts from the response `usage` (fallback: tiktoken estimate,
  flagged `est: true` in the log).
- Log every call: `logger.llm(session, kind, prompt_name, model, in_tok, out_tok, ms)`.
- Network/API errors (not injected faults): retry once, then raise.
- `--fake` (`CFG["app"]["fake"] = True`) → delegate to `llm/fake.py`.

**`llm/fake.py`**: deterministic canned responses for tests and offline runs (keep A's stub
behaviour working, add cases as needed).

Done when: `python -c` snippet calls both models A and B through Ollama and logs two lines.

## Step 2 — Dates and validator (Sat)

**`nlu/dates.py`**: `resolve(text_or_iso, session_date) -> "YYYY-MM-DD" | None` with
`dateparser` (`RELATIVE_BASE` = session date, `PREFER_DATES_FROM = "future"`);
`resolve_time("2 pm") -> "14:00"`.

**`nlu/validator.py`**: `validate(raw: str, state, session) -> tuple[Parsed | None, list[str]]`
- JSON parses; pydantic model matches `Intent` / `Parsed` (types, allowed services/intents).
- Dates → `dates.resolve`; reject a date before `session.date`; time inside opening hours.
- Pet name must be one of this customer's pets (get them once via
  `gateway.call("get_my_pets", ...)` and cache in `state.slots["pets"]`).
- Fill from `state.slots` what the customer gave earlier; recompute `missing`
  (book → pet, service, date, time; cancel → booking_ref or date).
- Return a list of human-readable errors for the repair prompt.

## Step 3 — Prompts v1 and v2 (Sat)

- `parse_v1.md`: one plain paragraph ("Extract the intent and details as JSON").
- `parse_v2.md`: role, session date + weekday, opening hours, customer's pets, already-collected
  details, the exact JSON schema, rules (one intent per request in order; resolve relative dates;
  never guess — list missing; out_of_scope definition; JSON only), and a few-shot block between
  `<!-- FEW_SHOT -->` markers that is removed when `CFG.prompts.few_shot` is false.
  Examples: missing details, two asks, out of scope, "book my usual", "forget my groomer".
- `agent_v1.md` / `agent_v2.md`: system prompt for A's ReAct loop. v2 rules: use tools, never
  state availability or bookings not from a tool result, check before booking, look up before
  cancelling, don't repeat a failed call, unavailable tool → say so honestly, the system asks
  for confirmation, business rules, saved customer facts (`{memory_facts}`), recent
  conversation (`{short_term}`), stay in scope, 1–3 short sentences. Agree wording with A.
- `repair.md`: errors + customer message + previous output → corrected JSON only.

Use `{placeholders}`; D's `budget.build` fills them.

## Step 4 — Parse with recovery (Sun)

**`nlu/parse.py`**: `parse(text, state, session) -> Parsed`
```text
messages = budget.build("parse", state, session, text)
raw = chat(messages, kind="parse")
parsed, errors = validate(raw)
if errors:
    log event("recovery", stage="repair", errors=errors)
    raw = chat(repair_messages, kind="repair"); parsed, errors = validate(raw)
    if errors:
        log event("recovery", stage="fallback")
        return Parsed([], fallback_question=templates.ask_for(...))
log event("recovery", stage="ok" | "repaired")
return parsed
```

`tests/test_parse.py`: relative dates from a fixed session date; past date rejected;
unknown pet flagged; two intents in order; invalid JSON → repair → fallback (use `fake.py`).

## Step 5 — Evaluation runner (Sun)

**`tests/run_eval.py`**
`python -m tests.run_eval --cases tests/cases [--model A] [--exp NAME] [--set k=v ...] [--only c_nlu.yaml]`
- For each case: reseed the DB, build the session from `customer`, `session_date`,
  `session_time`, apply `faults`, feed `turns` through `manager.handle_turn`, check `expect` and
  `end_state` in code, tag every log line with `case`.
- Write `results/<dir>/<exp>.csv`, one row per turn, plus a summary per category:
  - intent accuracy, slot accuracy (exact match per field), missing-detail detection
    (precision/recall), valid-JSON rate (before repair), repair rate, fallback rate,
  - tool-sequence match, end-state match, task success (all expects + end state),
  - LLM calls, input/output tokens, latency (mean, p95) per turn.
- Report the harder categories (`missing_details`, `multi_ask`) separately (required by 2b).

**`tests/cases/c_nlu.yaml`** (19 cases): 4 simple (incl. the FAQ "no agent" case), 6 missing
details, 5 multiple asks, 4 out of scope.

## Step 6 — Monday: experiments (all on the same frozen cases)

| Experiment | Runs | Reports |
| --- | --- | --- |
| 2(a) prompt improvement | `parse_v1` vs `parse_v2` | intent/slot accuracy, valid JSON, what changed and why |
| 2(b) two approaches | v2 zero-shot vs few-shot | same metrics, hard cases separate |
| 2(c) recovery | count from the log | % repaired, % fallback, accuracy after repair |
| 2(d) settings | temperature 0 vs 0.7 for parse; agent final wording 0 vs 0.5 | validity, accuracy, a few reply samples |
| 5(a) models | model A vs model B (and a hosted model if added) | quality + latency + tokens; recommend one |
| 5(b) optimisation | `fast_path` false vs true (or a 3B model for parse only) | tokens and latency before/after, quality unchanged |
| 5(c) monthly cost | `scripts/cost_estimate.py` | assumed daily workload × measured tokens/turn, before/after 5(b) |

`scripts/cost_estimate.py`: reads the log, computes tokens per conversation by experiment;
monthly cost = assumed conversations/day × 30 × tokens × price. For local models, price =
GPU server cost per hour ÷ measured throughput; also show what the same tokens would cost at a
hosted per-token price as a comparison. State every assumption.

## Step 7 — Tuesday: report sections

Task 2 and Task 5 (about 2.5 pages together), every number from `results/final/` and the log.

## Video share (about 3.5 min)

Show your commits; explain one design decision (e.g. why validation and repair happen in code,
not in the prompt); run `run_eval` on a small case file comparing v1 vs v2; describe one
problem you solved.
