# Architecture

## Modules

| Path | Responsibility |
|---|---|
| `agent/graph.py` | Builds the LangGraph workflow and its routing; `answer_question()` runs it. `build_graph(start=...)` can begin at another node (the repair benchmark starts at `validate`). |
| `agent/state.py` | The state dict shared by all nodes. |
| `agent/nodes/` | One file per step: `analyze`, `schema`, `generate_sql`, `validate`, `execute`, `repair`, `interpret`. |
| `llm/` | `model.py` (OpenRouter client), `prompts.py`, `sql_generator.py` (generate, repair, phrase answer). |
| `db.py` | Engine, schema introspection, read-only query execution. |
| `config.py` | Settings from `.env`. |
| `app/streamlit_app.py` | Chat UI; calls `run_agent()`, which never raises and returns a flat dict. |
| `evaluation/evaluate.py` | Scores the agent against the gold queries and the out-of-scope questions. |
| `evaluation/repair_benchmark.py`, `faults.py` | Measures the repair loop on gold queries with an injected mistake. |

## Routing

- After `generate_sql`: a normal query goes to `validate`; the model's `OUT_OF_SCOPE` reply goes
  straight to `interpret`, which returns a fixed refusal message (no LLM call, no SQL run).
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
- **Refusal through a sentinel, not a second model call.** The generation prompt tells the model
  to reply `OUT_OF_SCOPE` when the question is not about the movie tables or they cannot answer
  it. `is_out_of_scope()` recognises that reply (case, spaces and a trailing full stop are
  tolerated) and the graph routes around validation and execution. This costs no extra request
  per question. The trade-off against a separate classifier step is that one prompt now has two
  jobs, so a wrong refusal or a missed refusal is possible; both are measured by the evaluation
  (`out_of_scope.json`, `status = refused` for an in-scope question). The rule is a relevance
  filter. Safety stays with the validator and the read-only connection, so a question that
  slips through is still unable to change data.
- **The repair loop is measured by fault injection.** It only runs when a query fails, and a
  model that writes valid SQL never triggers it, so the main evaluation cannot show its value.
  The benchmark injects one realistic mistake into a gold query (checked to fail on the
  database), starts the real graph at `validate` and scores the final rows like any other
  question. Without the loop every case fails by construction, so the recovery rate is the
  loop's benefit. Faults are applied to text outside quotes and are drawn evenly from four
  types, with a fixed seed so the same cases come back each run.
- **Evaluation compares result rows**, not SQL text, because many different queries are correct.
  Comparing against text expectations was rejected: a query that dumped whole tables passed it.

## Known limitations

- Table-existence validation is a token scan; it cannot tell a table from a column or alias.
- `analyze` is a placeholder (whitespace trimming only). The refusal happens in `generate_sql`.
- The out-of-scope rule depends on the model following the prompt; there is no second check.
- The repair benchmark's faults are synthetic. They show how well the model fixes a given
  error message, not how often it produces one. The repair loop also cannot help with a query
  that runs but answers the wrong question.
- Dependencies are lower-bounded, not pinned.
- Default credentials in `docker-compose.yml` are for local development only.
