"""The workflow end to end with a fake LLM and fake database (no network needed)."""
from __future__ import annotations

import pytest

from agent import graph
from agent.nodes import execute, generate_sql, interpret, repair, schema, validate
from agent.state import new_state
from config import settings

GOOD_SQL = "SELECT COUNT(*) AS n FROM movies"


@pytest.fixture
def fake(monkeypatch):
    """Replace every external call. Tests set `calls` and the fake behaviours."""
    calls = {"generate": 0, "repair": 0, "execute": 0, "format": 0}

    monkeypatch.setattr(schema, "get_schema_text", lambda: "movies(movie_id integer)")
    monkeypatch.setattr(validate, "_known_tables", lambda: {"movies"})

    def count(name, fn):
        def wrapper(*args, **kwargs):
            calls[name] += 1
            return fn(*args, **kwargs)
        return wrapper

    def install(*, generate=lambda **_: GOOD_SQL, repair_fn=lambda **_: GOOD_SQL,
                run=lambda sql: [{"n": 50}], fmt=lambda q, rows: "There are 50 movies."):
        monkeypatch.setattr(generate_sql, "generate_sql", count("generate", generate))
        monkeypatch.setattr(repair, "repair_sql", count("repair", repair_fn))
        monkeypatch.setattr(execute, "run_query", count("execute", run))
        monkeypatch.setattr(interpret, "format_answer", count("format", fmt))

    install()
    return calls, install


def _raise(exc):
    def fn(*args, **kwargs):
        raise exc
    return fn


def test_success_needs_no_repair(fake):
    calls, _ = fake
    state = graph.answer_question("How many movies?")
    assert state["query_result"] == [{"n": 50}]
    assert state["final_answer"] == "There are 50 movies."
    assert state["retry_count"] == 0
    assert calls["repair"] == 0


def test_failed_query_is_repaired(fake):
    calls, install = fake
    outcomes = iter([RuntimeError('column "titel" does not exist'), [{"n": 50}]])

    def run(sql):
        outcome = next(outcomes)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    install(generate=lambda **_: "SELECT titel FROM movies", run=run)
    state = graph.answer_question("How many movies?")
    assert state["retry_count"] == 1
    assert state["query_result"] == [{"n": 50}]
    assert calls["repair"] == 1


def test_gives_up_after_max_retries(fake, monkeypatch):
    calls, install = fake
    monkeypatch.setattr(settings, "MAX_SQL_REPAIR_RETRIES", 2)
    install(run=_raise(RuntimeError("relation does not exist")))
    state = graph.answer_question("How many movies?")
    assert state["query_result"] is None
    assert state["retry_count"] == 2
    assert calls["repair"] == 2
    assert "couldn't answer" in state["final_answer"]
    assert "relation does not exist" in state["final_answer"]


def test_invalid_sql_never_reaches_the_database(fake):
    calls, install = fake
    install(generate=lambda **_: "DROP TABLE movies", repair_fn=lambda **_: "DELETE FROM movies")
    state = graph.answer_question("Delete everything")
    assert calls["execute"] == 0
    assert state["query_result"] is None


def test_llm_outage_is_reported_as_llm_error(fake):
    _, install = fake
    boom = _raise(RuntimeError("401 Missing Authentication header"))
    install(generate=boom, repair_fn=boom)
    state = graph.answer_question("How many movies?")
    assert "401" in state["llm_error"]
    assert state["query_result"] is None
    assert "language model" in state["final_answer"]


def test_summarize_false_skips_the_answer_call(fake):
    calls, _ = fake
    state = graph.answer_question("How many movies?", summarize=False)
    assert state["query_result"] == [{"n": 50}]
    assert state["final_answer"] == ""
    assert calls["format"] == 0


def test_summary_failure_keeps_the_rows(fake):
    _, install = fake
    install(fmt=_raise(RuntimeError("rate limited")))
    state = graph.answer_question("How many movies?")
    assert state["query_result"] == [{"n": 50}]
    assert "summarizing them failed" in state["final_answer"]


def test_run_agent_surfaces_the_real_error(fake):
    _, install = fake
    boom = _raise(RuntimeError("401 bad key"))
    install(generate=boom, repair_fn=boom)
    result = graph.run_agent("How many movies?")
    assert "401" in result["error"]


def test_out_of_scope_question_is_refused_and_nothing_runs(fake):
    calls, install = fake
    install(generate=lambda **_: "OUT_OF_SCOPE")
    state = graph.answer_question("What is the weather in Paris?")
    assert state["out_of_scope"] is True
    assert state["final_answer"] == interpret.OUT_OF_SCOPE_MESSAGE
    assert state["query_result"] is None
    assert (calls["execute"], calls["repair"], calls["format"]) == (0, 0, 0)


def test_a_refusal_is_an_answer_not_an_error(fake):
    _, install = fake
    install(generate=lambda **_: "out of scope.")
    result = graph.run_agent("Write me a poem")
    assert result["refused"] is True
    assert result["error"] is None
    assert (result["sql"], result["rows"]) == ("", [])
    assert result["answer"] == interpret.OUT_OF_SCOPE_MESSAGE


def test_a_normal_question_is_not_refused(fake):
    result = graph.run_agent("How many movies?")
    assert result["refused"] is False


def test_the_graph_can_start_at_validate_with_a_ready_made_query(fake):
    calls, install = fake
    outcomes = iter([RuntimeError('column "year" does not exist'), [{"n": 50}]])

    def run(sql):
        outcome = next(outcomes)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    install(run=run)
    state = new_state("How many movies?", summarize=False)
    state.update(schema="movies(movie_id integer)", generated_sql="SELECT year FROM movies")

    final = graph.build_graph(start="validate").invoke(state)

    assert calls["generate"] == 0          # the broken query was given, not generated
    assert calls["repair"] == 1
    assert final["retry_count"] == 1
    assert final["query_result"] == [{"n": 50}]
