# ServiceMate — Pet Grooming Assistant (Group 136, V29)

A chat assistant for a pet grooming centre. It understands a customer's request,
checks and books grooming slots through tools (asking for confirmation before any
change), survives an unreliable back-end, and remembers customers across visits.

- Course: BITS WILP Conversational AI (AIMLCZG521), Group Assignment 1
- Variant V29: domain = pet grooming centre, special challenge = unreliable back-end
  (tools fail about 20% of the time; retry, stop after 3 failures, tell the truth)

| Member | BITS ID | Owns |
| --- | --- | --- |
| A — Libin Luvis (lead) | 2025aa05106 | Agent core: CLI, state, router, ReAct loop, confirmation, guard, logger |
| B — Abhijith Sajeev | 2025aa05597 | Tools, gateway (faults, retry, idempotency), database |
| C — Grace Kurian | 2025aa05412 | LLM client, prompts, parsing + validation, evaluation, cost |
| D — Sreeja K | 2025aa05794 | Memory (short + long term), privacy, token budget, "book my usual" |

**Contributors and AI assistants: read `AGENTS.md` first**, then your task file in
`docs/tasks/`.

---

## Setup

Requires Python 3.11 and [Ollama](https://ollama.com).

```bash
git clone https://github.com/<owner>/servicemate-v29.git && cd servicemate-v29
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env

ollama pull qwen2.5:7b-instruct                         # model A
ollama pull llama3.1:8b                                 # model B

python -m servicemate.db.seed --reset                   # creates servicemate/db/servicemate.db
```

## Run

```bash
python -m servicemate.cli                               # prompts for customer ID and date
python -m servicemate.cli --customer 1 --date 2026-12-01 --time 10:00
python -m servicemate.cli --fake --customer 1 --date 2026-12-01   # no LLM, canned replies
```

Type `exit` to leave. Starting again as the same customer resumes an unfinished
confirmation.

## Tests and experiments

```bash
pytest -q                                               # unit tests

# evaluation over the frozen test cases (writes results/<dir>/<exp>.csv)
python -m tests.run_eval --cases tests/cases --model A --exp promptv2_fewshot
python -m tests.run_eval --cases tests/cases --model A --exp promptv1 --set prompts.parse=parse_v1.md
python -m tests.run_eval --cases tests/cases --model B --exp modelB

# returning customer across 4 dates (fresh program start per date)
python -m tests.run_sessions --cases tests/cases/d_memory.yaml --model A

# numbers for the report, computed from the log
python scripts/report_numbers.py logs/final/run.jsonl
python scripts/cost_estimate.py logs/final/run.jsonl
```

Final run (Monday): add `--set app.log_dir=logs/final --set app.results_dir=results/final --exp final`.
`logs/final/run.jsonl` is committed and never edited.

## Running on BITS Prayogshala

The GPU pod is deleted when the session ends and credit is charged per minute.

1. Launch the cheapest GPU that is free (RTX 3090 is enough for 7–8B models).
2. Clone, `pip install -r requirements.txt`, install Ollama, pull both models, seed the DB.
3. Run long jobs from a **notebook cell** (`!python -m tests.run_eval ...`). Terminal or
   background jobs do not keep the session alive.
4. Take screenshots into `docs/screenshots/`.
5. `git push` logs and results (or download them) **before** stopping the session.

## Configuration

All settings are in `config.yaml` (models, temperatures, prompt versions, fault rate,
retries, token budget, memory strategy, business rules). Override any value per run with
`--set section.key=value`; the experiment tag and settings are written to every log line.

## Repo layout

See `AGENTS.md` section 5. Short version: `servicemate/agent` (A), `servicemate/tools` +
`servicemate/db` (B), `servicemate/llm` + `servicemate/nlu` + `prompts/` (C),
`servicemate/memory` (D), `tests/`, `scripts/`, `logs/final/`, `results/final/`, `docs/`.

## Data

All customers, pets and bookings are synthetic. No real personal data.

## AI assistance

This project used AI coding assistants; meaningful use is disclosed in the report.
