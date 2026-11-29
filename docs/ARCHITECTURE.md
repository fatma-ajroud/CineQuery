# Architecture

## Modules

| Path | Responsibility |
|---|---|
| `agent/graph.py` | Builds the LangGraph workflow and its routing; `answer_question()` runs it. |
| `agent/state.py` | The state dict shared by all nodes. |
| `agent/nodes/` | One file per step: `analyze`, `schema`, `generate_sql`, `validate`, `execute`, `repair`, `interpret`. |
| `llm/` | `model.py` (OpenRouter client), `prompts.py`, `sql_generator.py` (generate, repair, phrase answer). |
| `db.py` | Engine, schema introspection, read-only query execution. |
| `config.py` | Settings from `.env`. |
| `app/streamlit_app.py` | Chat UI; calls `run_agent()`, which never raises and returns a flat dict. |
| `evaluation/evaluate.py` | Scores the agent against the gold queries. |

## Routing

- After `validate`: valid goes to `execute`; invalid goes to `repair` while retries remain,
  otherwise to `interpret`.
- After `execute`: success goes to `interpret`; a database error goes to `repair` while retries
  remain, otherwise to `interpret`.
- `repair` always goes back to `validate`. The limit is `MAX_SQL_REPAIR_RETRIES` (default 3).

## Failure handling

If the LLM call itself fails (bad key, quota, network), the node stores the message in
`llm_error` and the run continues through the normal retry path. The final answer and the UI
then show the real cause, and the evaluation counts the question as `llm_error` instead of
blaming the model's SQL.

## Design decisions

- **Whole schema in the prompt.** The database has 8 tables, so there is no retrieval step. The
  schema comes from the live database; table relationships are written by hand in `prompts.py`
  and must be updated if the schema changes.
- **Error feedback repair.** The repair prompt contains the failing SQL and the exact error,
  which is usually enough for the model to fix a wrong column or join.
- **Temperatures.** SQL generation and repair use 0 for repeatable output; the final answer
  uses 0.2 for natural phrasing.
- **Safety in layers.** The validator rejects non-`SELECT` statements and data-changing
  keywords. PostgreSQL enforces the rest: queries run in a read-only transaction with a
  statement timeout (`QUERY_TIMEOUT_MS`), because a validated `SELECT` can still call
  functions with side effects, such as `nextval()`, or run for a long time.
- **Evaluation compares result rows**, not SQL text, because many different queries are correct.
  Comparing against text expectations was rejected: a query that dumped whole tables passed it.

## Known limitations

- Table-existence validation is a token scan; it cannot tell a table from a column or alias.
- `analyze` is a placeholder (whitespace trimming only).
- Dependencies are lower-bounded, not pinned.
- Default credentials in `docker-compose.yml` are for local development only.
