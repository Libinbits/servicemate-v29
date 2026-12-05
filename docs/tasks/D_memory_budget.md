# Task file — D: memory, privacy and token budget

Read `AGENTS.md` first. This file says what D builds, in order, and when it is done.

**You own:** `servicemate/memory/` (`handler.py`, `long_term.py`, `short_term.py`,
`privacy.py`, `usual.py`, `budget.py`), `servicemate/db/schema/03_memory.sql`,
`prompts/memory_extract.md`, `prompts/summarize.md`, `tests/run_sessions.py`,
`tests/test_memory.py`, `tests/cases/d_memory.yaml`.

**Rubric you carry:** 4(b) short-term memory, 4(c) long-term memory, 4(d) privacy,
4(e) token budget, Task 6 own improvement ("book my usual"), 7(a) response-quality
evaluation, 7(c) evidence "memory after a restart".

**You review:** A's PRs.

Start: replace the `# STUB — owner: D` files on branch `feat/d-memory`.

---

## Short-term vs long-term (keep this distinction clear in code and report)

- **Short-term** = this session's conversation (`state.history`, `state.summary`). It is saved
  inside the session's `state_json` only so a restart can continue. A new session starts empty.
- **Long-term** = facts about the customer that last across sessions (`memory_facts`), saved
  only with consent, changed in place, deleted everywhere on "forget".

## Step 1 — Schema (Sat)

**`db/schema/03_memory.sql`**
```sql
CREATE TABLE IF NOT EXISTS memory_facts (
  customer_id    TEXT NOT NULL,
  key            TEXT NOT NULL,          -- groomer_pref, time_pref, pet_note:<pet>, ...
  value          TEXT NOT NULL,
  kind           TEXT NOT NULL,          -- preference | event
  consent        INTEGER NOT NULL,       -- always 1: nothing is saved without a yes
  source_session TEXT NOT NULL,
  created_date   TEXT NOT NULL,
  updated_date   TEXT NOT NULL,
  PRIMARY KEY (customer_id, key)
);
CREATE TABLE IF NOT EXISTS session_summaries (
  session_id TEXT PRIMARY KEY, customer_id TEXT NOT NULL, summary TEXT NOT NULL
);
```

## Step 2 — Long-term memory (Sat)

**`memory/long_term.py`**
- `save(customer_id, facts, session)`: upsert on `(customer_id, key)` → a changed fact
  **replaces** the old value (update `updated_date`, keep `created_date`). Log `event("memory",
  op="save"|"update", key=...)` (no values in the log).
- `forget(customer_id, key) -> int`: delete the row; remove the value from
  `session_summaries` and from the current `state.summary` / `state.history` mentions; return
  rows touched. Log `event("memory", op="forget", key=...)`.
- `recall(customer_id, query, k=5)`: always filtered by customer. Ranking from
  `CFG.memory.ranking`: `relevance_recency` = 0.7 × keyword overlap + 0.3 × recency;
  `recency` = newest first (the alternative for 4c).
- `list_all(customer_id)`.
- `offer_new_facts(state, session) -> str | None`: run `memory_extract.md` on the last user
  message (only when it contains preference-like words, to save tokens); drop facts already
  stored with the same value; if any remain, set `state.pending` to a `save_memory` Pending and
  return "Shall I remember that you prefer Anu and morning slots?".

## Step 3 — Privacy (Sat)

**`memory/privacy.py`**
- `mask(text)`: replace phone numbers, emails, and customer names with `[phone]`, `[email]`,
  `[name]` (used by A's logger on every free-text field).
- `remember_answer(customer_id) -> str`: the truthful answer to "What do you remember about me?"
  built only from `list_all` + this customer's past bookings; "Nothing yet" if empty.
- Rules for the report: ask before saving; per-customer filtering everywhere; no personal
  details in logs; forget removes everywhere; what is never stored (payment, phone in memory).

## Step 4 — Memory path (Sun)

**`memory/handler.py`**: `handle(parsed, state, session) -> str` for intents
`save_preference` (set pending → ask consent), `update_preference` (save after consent — the
value replaces the old one), `forget` (delete now, confirm "Done, I've forgotten your groomer
preference."), `recall_memory` (`privacy.remember_answer`).

## Step 5 — Short-term memory: two strategies (Sun)

**`memory/short_term.py`**
- `add_turn(state, user, assistant)`: append both to `state.history`.
- `render(state) -> list[dict]` by `CFG.memory.short_term`:
  - `window`: last `window_turns` turns;
  - `summary`: `state.summary` (refreshed with `summarize.md` every 4 turns, logged as an LLM call)
    + the last 2 turns.
- On session end, write `state.summary` (or a summary of the window) to `session_summaries`.

## Step 6 — Token budget (Sun)

**`memory/budget.py`**: `build(kind, state, session, text=None) -> list[dict]`
- Fill the prompt template for `kind` (`parse`, `repair`, `agent`, `extract`, `summary`) with:
  system prompt, customer's pets, collected slots, pending summary, scratchpad (tool results),
  recalled long-term facts, short-term history, the user message.
- Limit = `budget.total_tokens - budget.reply_tokens`. Count with tiktoken (approximate for
  Ollama models — say so in the report).
- `priority` strategy: cut lowest priority first — oldest history, then summary detail, then
  low-ranked facts; never cut system prompt, user message, pending, or the latest tool result.
  `oldest_first` strategy (the alternative for 4e): drop the oldest messages regardless of type.
- Log every cut: `event("budget_cut", kind, part, tokens_removed, total_before, total_after)`.
- Also log the share per part (system / memory / history / tools / user) for the report's
  "how the prompt is shared" table.

## Step 7 — Own improvement: "book my usual" (Sun)

**`memory/usual.py`**: `usual_booking(customer_id) -> dict | None` from saved preferences +
the most frequent past service: `{"pet", "service", "groomer", "time_pref"}`. A calls it for the
`book_usual` intent. Measure: turns and tokens per rebooking with vs without it.

## Step 8 — Tests and the session runner (Sun)

**`tests/run_sessions.py`**: `python -m tests.run_sessions --cases tests/cases/d_memory.yaml --model A`
- For each `sessions:` entry: start a **fresh process** (`subprocess` running the CLI with
  `--customer --date` and piped input, or a fresh in-process start that reloads everything from
  the DB), feed the turns, then check `memory_has` / `memory_absent` against the DB, all
  `session_summaries`, and the prompts sent (from the log, masked).

**`tests/cases/d_memory.yaml`** (6 cases): the 4-date journey for C001 (1, 8, 15, 22 Dec):
consent save, "book my usual", changed fact, forget, "what do you remember", forgotten fact
never returns; plus one consent-declined case and one "another customer can't see my facts".

**`tests/test_memory.py`**: upsert replaces; forget removes from facts + summaries; recall is
filtered by customer; mask hides phone/email; budget never exceeds the limit and logs cuts.

## Step 9 — Monday: experiments and evidence

| Experiment | Compare | Report |
| --- | --- | --- |
| 4(b) short-term | `window` (try 4 and 8 turns) vs `summary` on session 1 | tokens per turn, which details each forgot |
| 4(c) long-term ranking | `relevance_recency` vs `recency` | right fact in top-k for the session cases |
| 4(e) budget | `priority` vs `oldest_first` at the same limit | how often a needed detail was cut, tokens |
| Task 6 improvement | with vs without "book my usual" | turns + tokens per rebooking |
| 7(a) quality | 30 sampled final replies, 2 raters, 1–5 on correctness, grounded in tool results, completeness, tone | mean per criterion + rater agreement |

Evidence screenshot: memory after a restart (session 2 greeting uses session 1's facts;
session 4 shows the forgotten fact is gone).

## Step 10 — Tuesday: report sections

Task 4 (b–e), Task 6 own improvement, 7(a). Numbers from `results/final/` and the log.

## Video share (about 3.5 min)

Show your commits; explain one design decision (e.g. upsert for changed facts and forget across
facts + summaries); run `run_sessions` for the 4-date journey; describe one problem you solved.
