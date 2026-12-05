# Task file — B: tools, gateway and database

Read `AGENTS.md` first. This file says what B builds, in order, and when it is done.

**You own:** `servicemate/tools/` (`gateway.py`, `booking.py`, `catalog.py`, `rules.py`,
`schemas.py`), `servicemate/db/connection.py`, `servicemate/db/seed.py`,
`servicemate/db/schema/01_domain.sql`, `tests/test_gateway.py`, `tests/test_tools.py`,
`tests/cases/b_rules_failures.yaml`.

**Rubric you carry:** 3(a) tools + safety checks, 3(d) domain failures, Task 6 special
challenge (unreliable back-end), 7(c) evidence "recovery from a failure".

**You review:** C's PRs.

Start: replace the `# STUB — owner: B` files on branch `feat/b-gateway`.

---

## Step 1 — Schema and seed data (Sat)

**`db/schema/01_domain.sql`** (suggested; keep names, add columns if needed)
```sql
CREATE TABLE customers (customer_id TEXT PRIMARY KEY, name TEXT, phone TEXT);
CREATE TABLE pets (pet_id TEXT PRIMARY KEY, customer_id TEXT REFERENCES customers,
                   name TEXT, species TEXT, size TEXT CHECK (size IN ('small','medium','large')));
CREATE TABLE groomers (groomer_id TEXT PRIMARY KEY, name TEXT);
CREATE TABLE services (service TEXT PRIMARY KEY, minutes INTEGER);
CREATE TABLE slots (slot_id TEXT PRIMARY KEY, groomer_id TEXT REFERENCES groomers,
                    date TEXT, start TEXT, minutes INTEGER);           -- 45 or 90
CREATE TABLE bookings (booking_ref TEXT PRIMARY KEY, pet_id TEXT REFERENCES pets,
                       slot_id TEXT REFERENCES slots, service TEXT, status TEXT,  -- booked|cancelled
                       idem_key TEXT UNIQUE, created_at TEXT);
CREATE TABLE faq (faq_id INTEGER PRIMARY KEY, question TEXT, answer TEXT, keywords TEXT);
```

**`db/seed.py`** — `python -m servicemate.db.seed --reset` deletes the DB file and runs
`schema/01_domain.sql`, `02_sessions.sql`, `03_memory.sql` in order, then inserts:
- customers C001–C010 (synthetic names; phones like `+91-90000-000NN`);
- 14 pets: at least 3 large dogs, one customer with two pets (C002), C001 = Asha with
  **Bruno** (large dog) — test cases depend on C001/Bruno;
- 3 groomers (Anu, Ravi, Meera); the 4 services with minutes from `config.yaml`;
- slots for 1–31 Dec 2026, 09:00–19:00, each groomer a mix of 45- and 90-minute slots;
- some existing bookings: Bruno has a bath on Fri 4 Dec 11:00; the 10:00 90-minute slots on
  21 Dec are all taken (needed by "slot taken" cases);
- 10 FAQ rows (opening hours, services and prices, what to bring, vaccination, late arrival,
  location, payment methods, cancellation policy, pick-up time, puppies).

**`db/connection.py`**: `get() -> sqlite3.Connection` (row factory = `sqlite3.Row`,
foreign keys on, path from `CFG["app"]["db_path"]`).

Done when: `seed --reset` runs twice in a row without errors and `sqlite3` shows the data.

## Step 2 — Read tools (Sat)

All tools take `customer_id` as a keyword argument (injected by the gateway) and return plain
dicts/lists. Signatures and return shapes: `AGENTS.md` section 6.

- `catalog.get_faq(query, customer_id)`: keyword overlap between query and `faq.keywords`;
  best row or `None` → gateway returns `Result("ok", data=None)` and the workflow says it
  doesn't know.
- `catalog.get_my_pets(customer_id)`.
- `booking.check_slots(date, service, pet_id, customer_id, time=None)`: free slots that day
  where service fits and large dogs get 90-minute slots only; `requested_free` tells whether
  `time` itself is free; up to 5 free slots, nearest to `time` first.
- `booking.get_my_bookings(customer_id, status="upcoming")`: upcoming = date/start ≥
  `session.now` (pass `now` in from the gateway).

**`tools/schemas.py`**: `for_llm(exclude) -> list[dict]` in OpenAI tools format, with clear
descriptions ("Check free grooming slots for one pet on one date. Always call before booking.").
Do not include `customer_id` or `idem_key` in any schema.

## Step 3 — Write tools + rules (Sun)

**`tools/rules.py`** — each raises `BusinessRuleError("<customer-friendly reason>")`:
- `check_within_hours(start, minutes)`, `check_not_past(date, start, now)`,
- `check_slot_fits(service, slot, pet)` (minutes; large dog → 90-minute slot),
- `check_active_limit(pet_id)` (max 2 upcoming), `check_no_overlap(pet_id, slot)`,
- `check_cancel_cutoff(booking, now)` (≥ 2 hours before start).

**`booking.book_grooming(pet_id, slot_id, service, customer_id, idem_key, now)`**
1. If a booking with this `idem_key` exists → return it unchanged (idempotency).
2. Run the rules; check the slot is still free.
3. Insert with a new `booking_ref` (`B` + 4 digits) and the `idem_key` (column is UNIQUE).

**`booking.cancel_booking(booking_ref, customer_id, idem_key, now)`**: ownership, cutoff, set
status `cancelled`; cancelling an already-cancelled booking returns it unchanged (idempotent).

## Step 4 — The gateway (Sun) — challenge 4 lives here

**`tools/gateway.py`**: `call(tool, args, session, state, idem_key=None) -> Result`

```text
if tool in state.blocked_tools: return Result("unavailable", tool)
validate args with a pydantic model per tool  -> Result("error", error="...") on bad input
check ownership of pet_id / booking_ref against session.customer_id -> Result("refused", ...)
for attempt in 1..max_consecutive_failures:
    try:
        maybe_fail(tool)                       # random < fault_rate -> raise TransientError
        data = TOOL(**args, customer_id=..., idem_key=..., now=session.now)
        if write tool and fail_after_commit: raise TransientError   # "reply lost" edge case
        log tool ok; return Result("ok", tool, data, attempts=attempt)
    except BusinessRuleError as e: log refused; return Result("refused", error=str(e))  # never retried
    except TransientError: log fail; sleep(retry_waits_s[attempt-1]) if more attempts remain
state.blocked_tools.append(tool); log event("tool_blocked")
return Result("unavailable", tool, error="service temporarily unavailable", attempts=3)
```
- Random generator: `random.Random(CFG.reliability.seed)` created once per run, so the same
  run gives the same failures (reproducible log).
- Forced failures for tests: `faults: {force: {tool: check_slots, fails: 3}}` in a case →
  `run_eval` sets an override that makes the next N calls of that tool fail.
- `fail_after_commit` only affects write tools: the row is saved, then the "reply" fails, the
  retry finds the `idem_key` and returns the same booking — **one row, reported as booked**.
- Every attempt writes one `logger.tool(...)` line (`attempt`, `status`, `error`).

## Step 5 — Tests (Sun)

`tests/test_tools.py`: each rule refuses correctly; large dog cannot take a 45-minute slot;
idempotent book returns the same ref; cancel cutoff.

`tests/test_gateway.py` (must pass before Monday):
- 1 forced failure → retried → `ok`, `attempts == 2`;
- 3 forced failures → `unavailable`, tool in `blocked_tools`, **no 4th call**;
- `fail_after_commit` → exactly one booking row, `status == "ok"`;
- business rule → `refused`, not retried (1 attempt);
- another customer's pet → `refused`.

`tests/cases/b_rules_failures.yaml` (11 cases): 5 business-rule refusals (cancel within 2 h,
not your pet, large dog in 45-min slot, 3rd active booking, past date) + 6 failure cases (one
failure then success, 3 in a row on `check_slots`, 3 in a row on `book_grooming` after confirm,
fail after commit, failure on step 2 of check → book, read-only workflow when
`get_my_bookings` is down). Each with the expected reply words and end state.

## Step 6 — Monday: experiments and evidence

- Run your cases with faults forced, and one full pass of all cases with `fault_rate: 0.2`.
  Report: retries per 100 calls, % turns recovered without the customer noticing, % that ended
  in an honest "unavailable", false-success count (must be 0), duplicate bookings (must be 0).
- Expected vs actual table for the challenge, including the after-commit edge case.
- Evidence screenshot: recovery from a failure (log lines + the customer-facing reply).

## Step 7 — Tuesday: report sections

3(a) tools, input checks, ownership, confirmation, no duplicates; 3(d) failures + restart
(with A); Task 6 challenge: design, edge case, expected vs actual, and the design decision it
forced (e.g. idempotency keys created when the action is saved, not when it runs).

## Video share (about 3.5 min)

Show your commits; explain the retry/stop-after-3/idempotency design; run
`pytest tests/test_gateway.py -v` and one forced-failure chat; describe one problem you solved.
