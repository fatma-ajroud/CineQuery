"""Basic checks that need neither an LLM nor a database."""
from __future__ import annotations

import pytest

from agent.nodes import validate
from agent.nodes.validate import validate_node
from agent.state import new_state
from llm.sql_generator import _clean_sql


@pytest.fixture(autouse=True)
def fixed_schema(monkeypatch):
    """Validation looks up table names in the database; fix them for these tests."""
    monkeypatch.setattr(validate, "_known_tables", lambda: {"movies", "directors"})


def test_new_state_defaults():
    state = new_state("How many movies?")
    assert state["question"] == "How many movies?"
    assert state["retry_count"] == 0
    assert state["summarize"] is True


def test_clean_sql_strips_fences_and_semicolon():
    assert _clean_sql("```sql\nSELECT 1;\n```") == "SELECT 1"
    assert _clean_sql("SELECT 1;") == "SELECT 1"


@pytest.mark.parametrize(
    ("sql", "message"),
    [
        ("", "Empty"),
        ("DELETE FROM movies;", "Only SELECT"),
        ("SELECT 1; SELECT 2;", "exactly one"),
        ("SELECT * FROM movies; DROP TABLE movies", "exactly one"),
        ("WITH d AS (DELETE FROM movies RETURNING *) SELECT * FROM d", "Forbidden"),
        ("SELECT 1", "no known table"),
    ],
)
def test_validate_rejects(sql, message):
    result = validate_node({"generated_sql": sql})
    assert result["validation_result"] is False
    assert message.lower() in result["validation_error"].lower()


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM movies WHERE release_year > 2015;",
        "SELECT REPLACE(title, 'The ', '') FROM movies",  # REPLACE() is a normal function
        "WITH t AS (SELECT * FROM movies) SELECT COUNT(*) FROM t",
        "SELECT title FROM movies WHERE title ILIKE '%delete%'",  # keyword inside a string
    ],
)
def test_validate_accepts(sql):
    assert validate_node({"generated_sql": sql})["validation_result"] is True
