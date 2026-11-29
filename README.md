# CineQuery

Ask a movie database questions in plain English. CineQuery turns the question into
PostgreSQL, checks it, runs it, repairs it if it fails, and answers in a sentence.

> *How well can an LLM, orchestrated with LangGraph, translate natural-language
> questions into correct SQL over a relational database, and recover from its own errors?*

## How it works

```mermaid
flowchart LR
    A[analyze] --> B[schema] --> C[generate SQL] --> D{validate}
    D -- valid --> E{execute}
    D -- invalid --> R[repair]
    E -- error --> R
    R --> D
    E -- rows --> F[interpret]
    D -. retries used up .-> F
    E -. retries used up .-> F
```

1. **schema**: reads the live table and column list from PostgreSQL.
2. **generate SQL**: the LLM gets the schema, the table relationships and four worked examples.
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
9 complex), each with a gold SQL query.

```bash
python -m evaluation.evaluate            # add --limit 5 for a quick trial
```

The gold query is executed on the live database and its rows are compared with the rows
of the agent's SQL: same rows, ignoring order, column names and number formatting. Extra
or missing rows or columns count as wrong. LLM outages are reported separately and are
not counted against the model. The report, with accuracy, a 95% confidence interval,
the effect of the repair loop and latency, is written to `evaluation/RESULTS.md`.

A full run needs at least 38 LLM requests. OpenRouter's free tier has been limited to
50 requests per day (more with credit), so check the current limit before a full run.

## Tests

```bash
pytest -q        # graph, validation and scoring tests need no LLM or database;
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
app/          Streamlit chat UI
agent/        LangGraph workflow: graph.py, state.py, nodes/ (one file per step)
llm/          OpenRouter client, prompts, SQL generation and repair
database/     schema.sql, seed.sql (50 movies), ER overview
evaluation/   questions.json, evaluate.py
tests/        pytest suite
docs/         ARCHITECTURE.md (design decisions, limitations)
config.py, db.py, docker-compose.yml, .env.example
```

## Limitations

- The dataset is small (50 movies) and the whole schema fits in the prompt, so there is no
  schema retrieval step. A larger database would need one.
- The `analyze` step only trims the question. Refusing questions that are not about movies
  is not implemented.
- Validation is a first filter. The database connection being read-only is the real guarantee.
- 38 questions give wide confidence intervals; small differences between models are not significant.
