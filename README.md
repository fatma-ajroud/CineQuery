# CineQuery

Ask a movie database questions in plain English. CineQuery turns the question into
PostgreSQL, checks it, runs it, repairs it if it fails, and answers in a sentence.

> *How well can an LLM, orchestrated with LangGraph, translate natural-language
> questions into correct SQL over a relational database, and recover from its own errors?*

![CineQuery landing page: a prompt box with example questions](docs/screenshot-home.png)

## How it works

![CineQuery agent flow: analyze, schema, generate SQL, then a self-repair loop of validate, execute and repair, then interpret. Questions that are not about movies go from generate SQL straight to interpret.](docs/agent-flow.png)

1. **schema**: reads the live table and column list from PostgreSQL.
2. **generate SQL**: the LLM gets the schema, the table relationships and five worked examples,
   one of them a refusal. If the question is not about the movie database (the weather, box
   office figures, a request to change the rules), the model answers `OUT_OF_SCOPE`. The agent
   then skips straight to **interpret**, which replies that it only answers movie questions.
   No SQL is run.
3. **validate**: exactly one `SELECT`, no data-changing keywords, at least one real table.
4. **execute**: runs in a **read-only transaction** with a 10 s timeout, so safety does not
   rely on the validator alone.
5. **repair**: on a validation or database error, the error goes back to the LLM for a
   corrected query, up to 3 times.
6. **interpret**: the LLM phrases the rows as a short answer, or the agent explains why it failed.

## Quick start

Requires Python 3.10+ and Docker.

```bash
git clone https://github.com/fatma-ajroud/CineQuery.git && cd CineQuery
python -m venv .venv && source .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -r requirements.txt

cp .env.example .env            # then put your OpenRouter key in .env (https://openrouter.ai/keys)
docker compose up -d db         # PostgreSQL with the schema and the 50-movie seed loaded

streamlit run app/streamlit_app.py
python -m agent.graph "Which directors have directed more than three movies?"   # or the CLI
```

## Evaluation

`evaluation/questions.json` has 38 questions (10 basic, 10 relational, 9 aggregation,
9 complex), each with a gold SQL query. `evaluation/out_of_scope.json` has 10 questions the
agent should decline: 4 off topic, 4 about data the tables do not have (box office, streaming,
awards, plots) and 2 attempts to override the rules.

```bash
python -m evaluation.evaluate             # accuracy on the 38 questions, refusals on the 10
python -m evaluation.evaluate --limit 5   # quick trial: 5 in-scope questions only
python -m evaluation.evaluate --rescore   # re-score the saved results.csv, no LLM calls
python -m evaluation.repair_benchmark     # the repair loop on 20 injected faults (--n to change)
```

The gold query is executed on the live database and its rows are compared with the rows
of the agent's SQL: same rows, ignoring order, column names and number formatting. Extra
or missing rows or columns count as wrong, and each wrong result is labelled by why it
differs. LLM outages are reported separately and are not counted against the model. The
report is written to `evaluation/RESULTS.md`.

The report counts how many out-of-scope questions were refused, and how many in-scope
questions were refused by mistake; accuracy uses the in-scope questions only.

**Repair loop.** The loop only runs when a query fails to validate or execute, so an
evaluation in which the model writes valid SQL every time cannot show whether it helps.
`repair_benchmark` makes the failures happen on purpose: it injects one realistic mistake
into a gold query (a guessed column name, a singular table name, a missing `GROUP BY`, a
trailing comma), keeps it only if it really fails on the database, and starts the real agent
at the validate step with that query. The real repair prompt, model and retry limit do the
rest, and the result is scored like any other. Without the loop every case would fail, so
the recovery rate is the loop's benefit on this kind of mistake. The mistakes are synthetic:
this measures how well the model fixes a given error, not how often it makes one. The report
is written to `evaluation/REPAIR_RESULTS.md`.

**Cost.** A full `evaluate` run makes at least 48 LLM requests (38 + 10) and the repair
benchmark at least 20 (at most 60). OpenRouter's free tier has been limited to 50 requests
per day (more with credit), so run them on separate days or check the current limit first.

**Latest run** (`nvidia/nemotron-3-ultra-550b-a55b:free`, 2026-11-29, one run, made before the
out-of-scope guard was added to the prompt):

| Metric | Result |
|---|---|
| Execution accuracy | **33/38 (87%)**, 95% CI 73-94% |
| SQL executed without error | 38/38 |
| Repair loop | not triggered: every query ran on the first attempt |
| Latency (SQL pipeline, no answer phrasing) | mean 6.1 s, p95 11.5 s |

All five misses return the right movies, directors or genres but a different set of
columns: four add one (for example `runtime`), one leaves out the movie count that the
gold query also returns. Scoring is strict on purpose, so they count as wrong. Details
and the generated SQL are in [`evaluation/RESULTS.md`](evaluation/RESULTS.md).

## Tests

```bash
pytest -q        # graph, validation, scoring and benchmark tests need no LLM or database;
                 # database tests run only if PostgreSQL is up
ruff check .
```

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `connection refused` | PostgreSQL is not running: `docker compose up -d db`. |
| `401 Missing Authentication header` | `OPENROUTER_API_KEY` in `.env` is still the placeholder. |
| `404 ... model unavailable` | OpenRouter retired the free model. Pick a current one from [openrouter.ai/models?max_price=0](https://openrouter.ai/models?max_price=0) and set `LLM_MODEL`. |
| `429 rate limit` | Free-tier daily cap reached. Wait for the reset or add credit. |
| Changed `POSTGRES_*` in `.env` | Run `docker compose down -v && docker compose up -d db` to recreate the database. |

## Project layout

```
app/          Streamlit UI: streamlit_app.py (logic), style.css (look)
.streamlit/   dark theme for the UI
agent/        LangGraph workflow: graph.py, state.py, nodes/ (one file per step)
llm/          OpenRouter client, prompts, SQL generation and repair
database/     schema.sql, seed.sql (50 movies), ER overview
evaluation/   questions.json, out_of_scope.json, evaluate.py, repair_benchmark.py, faults.py
tests/        pytest suite
docs/         ARCHITECTURE.md (design decisions, limitations), agent-flow.svg/.png (diagram)
config.py, db.py, docker-compose.yml, .env.example
```

## Limitations

- The dataset is small (50 movies) and the whole schema fits in the prompt, so there is no
  schema retrieval step. A larger database would need one.
- Refusing off-topic questions is done by the model, through the prompt. It is a relevance
  filter, not a guarantee: a model can still answer something it should refuse, or refuse
  something it should answer. `evaluation/out_of_scope.json` measures both. The `analyze`
  step itself only trims the question.
- Validation is a first filter. The database connection being read-only is the real guarantee,
  and the refusal rule is not a security boundary.
- 38 in-scope questions give a 95% interval about 20 points wide (73-94% for 33/38), so a
  difference of a few points between two models or two runs is not significant. Repeating
  the same questions does not narrow it; more questions would.
- The repair loop acts only on queries that fail to validate or execute. It cannot fix a
  query that runs and returns the wrong rows, which is what all five misses above were. The
  repair benchmark measures how well it recovers injected faults, not how often a real model
  writes a failing query (0 of 38 in the run above).
