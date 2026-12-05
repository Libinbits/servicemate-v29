# Interfaces — conventions not visible from signatures alone

Contracts (signatures, return shapes, tools, log line) are in `AGENTS.md` section 6, and
the data classes are in `core/models.py`. This file records the small conventions that
the modules rely on between each other.

## Session state shapes

- `state.pending`: `asdict(Pending)` or `None`.
- `state.goals`: list of `asdict(Intent)`, oldest first. The ReAct loop pops the front goal
  when the model answers with text.
- `state.scratchpad`: one entry per tool step of the current task:
  `{"call": {"name": str, "args": dict, "call_id": str}, "result": asdict(Result)}`.
  It is cleared when every goal is done. `memory.budget.build("agent", ...)` must turn each
  entry into an assistant `tool_calls` message plus a `tool` message (content =
  `json.dumps(result)`), because that is how the model sees observations.
- `state.turn_results`: list of `asdict(Result)` for tools run in this turn (reset each turn).
  `agent/guard.py` reads it to allow "booked"/"cancelled".
- `state.slots`: details collected so far (`pet`, `service`, `date`, `time`, `booking_ref`).
  C may cache the customer's pets under `state.slots["pets"]`.

## Write tools

`book_grooming` and `cancel_booking` are write tools. The loop never runs them; it saves a
`Pending(kind="tool", idem_key=uuid4().hex)` and `agent/confirm.py` runs it after a yes.

## Logger

- `obs.logger.set_turn(n)` is called by the manager at the start of each turn; every later
  line carries that `turn`.
- `obs.logger.llm(session, kind, prompt, model, in_tok, out_tok, ms)` is called by
  `llm/client.py`, once per LLM call.
- `obs.logger.tool(session, tool, attempt, status, error=None)` is called by
  `tools/gateway.py`, once per attempt.
- `obs.logger.event(session, name, **fields)` is for everything else (`route`, `guard`,
  `budget_cut`, `recovery`, `memory`, `turn`, `react_step`, `tool_blocked`).

## Fake mode

`--fake` sets `CFG["app"]["fake"] = True`. `llm/client.py` then answers from `llm/fake.py`.

## Extra helper (request to B)

`tools.catalog.get_customer(customer_id) -> dict | None` returns `{"customer_id", "name"}`.
The CLI uses it to reject unknown IDs and fill `Session.customer_name` without running SQL
outside `tools/`. It is not an LLM tool.
