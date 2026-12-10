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

The commands below are for macOS/Linux (bash or zsh), where `\` at the end of a line
continues the command on the next line. On Windows, put each command on one line, or use
`^` (Command Prompt) or `` ` `` (PowerShell) instead of `\`.

```bash
pytest -q                                               # unit tests
```

### Experiments (development)

`run_eval` writes `logs/dev/<exp>.jsonl` and `results/dev/<exp>.csv` (both git-ignored).
Use `--only <file>.yaml` to run a single case file.

```bash
python -m tests.run_eval --cases tests/cases --model A --exp promptv2_fewshot
python -m tests.run_eval --cases tests/cases --model A --exp promptv1 --set prompts.parse=parse_v1.md
python -m tests.run_eval --cases tests/cases --model B --exp modelB

# returning customer across 4 dates (fresh program start per date); prints the pass count
python -m tests.run_sessions --cases tests/cases/d_memory.yaml --model A
```

### Final results (reproduce `logs/final/` and `results/final/`)

One run per case file. The logger **appends**, so delete the old `.jsonl` before a rerun.

```bash
python -m tests.run_eval --cases tests/cases --only a_multistep.yaml --model A --exp final_a_react \
    --set app.log_dir=logs/final --set app.results_dir=results/final
python -m tests.run_eval --cases tests/cases --only b_rules_failures.yaml --model A --exp final_b \
    --set app.log_dir=logs/final --set app.results_dir=results/final
python -m tests.run_eval --cases tests/cases --only c_nlu.yaml --model A --exp final_c \
    --set app.log_dir=logs/final --set app.results_dir=results/final
python -m tests.run_sessions --cases tests/cases/d_memory.yaml --model A \
    --log-out logs/final/final_d.jsonl --results-out results/final/final_d.csv
```

| Output | Made by | Contents |
| --- | --- | --- |
| `results/final/final_a_react.csv` + `logs/final/final_a_react.jsonl` | `run_eval` | A cases (multi-step, ReAct) |
| `results/final/final_b.csv` + `logs/final/final_b.jsonl` | `run_eval` | B cases (business rules, failures) |
| `results/final/final_c.csv` + `logs/final/final_c.jsonl` | `run_eval` | C cases (NLU) |
| `results/final/final_d.csv` + `logs/final/final_d.jsonl` | `run_sessions` | D cases (memory across sessions; log `exp` is `memory_test`) |

Files in `logs/final/` and `results/final/` are committed and never edited by hand.

### Numbers for the report

```bash
# Appendix A pass/fail table (reads one results CSV, writes results/final/appendix_a.csv;
# cases not in that CSV are marked "not run")
python scripts/appendix_a.py results/final/final_a_react.csv

# monthly cost estimate (run with -m)
# measured from the logs: conversations, tokens per conversation, tokens per second
# you supply: daily traffic, GPU price per hour, hosted price per 1M tokens (example values below)
python -m scripts.cost_estimate \
    --log logs/final/final_a_react.jsonl --log logs/final/final_b.jsonl \
    --log logs/final/final_c.jsonl --log logs/final/final_d.jsonl \
    --conversations-per-day 200 --gpu-cost-per-hour 0.50 --hosted-price-per-million-tokens 0.60
```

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
