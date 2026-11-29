"""The repair benchmark: fault injection, case selection, running and the report.

Everything but the last test runs without a database or an LLM.
"""
from __future__ import annotations

import json
from collections import Counter

import pandas as pd
import pytest

from evaluation import faults
from evaluation import repair_benchmark as rb

# ---------------------------------------------------------------- fault injection


@pytest.mark.parametrize(
    ("fault", "sql", "expected"),
    [
        ("wrong_column", "SELECT title FROM movies WHERE release_year = 1994;",
         "SELECT title FROM movies WHERE year = 1994;"),
        ("wrong_column",
         "SELECT COUNT(*) FROM ratings r JOIN movie_genres g ON r.movie_id = g.movie_id",
         "SELECT COUNT(*) FROM ratings r JOIN movie_genres g ON r.id = g.id"),
        ("wrong_table", "SELECT COUNT(*) FROM movies", "SELECT COUNT(*) FROM movie"),
        ("missing_group_by",
         "SELECT g.name, COUNT(*) FROM genres g JOIN movie_genres mg ON g.genre_id = mg.genre_id "
         "GROUP BY g.name HAVING COUNT(*) < 3;",
         "SELECT g.name, COUNT(*) FROM genres g JOIN movie_genres mg ON g.genre_id = mg.genre_id "
         "HAVING COUNT(*) < 3;"),
        ("missing_group_by",
         "SELECT g.name, COUNT(*) FROM genres g GROUP BY g.name ORDER BY 2 DESC",
         "SELECT g.name, COUNT(*) FROM genres g ORDER BY 2 DESC"),
        ("syntax_error", "SELECT COUNT(*) FROM movies;", "SELECT COUNT(*), FROM movies;"),
    ],
)
def test_each_fault_makes_one_small_change(fault, sql, expected):
    assert faults.FAULTS[fault](sql) == expected


@pytest.mark.parametrize(
    ("fault", "sql"),
    [
        ("wrong_column", "SELECT COUNT(*) FROM movies"),         # no column to rename
        ("wrong_table", "SELECT 1"),                             # no table to rename
        ("wrong_table", "SELECT * FROM movie_directors"),        # not the table `directors`
        ("missing_group_by", "SELECT COUNT(*) FROM movies"),     # no GROUP BY to drop
        ("syntax_error", "SELECT 1"),                            # no FROM
    ],
)
def test_a_fault_that_does_not_apply_returns_none(fault, sql):
    assert faults.FAULTS[fault](sql) is None


def test_text_inside_string_literals_is_left_alone():
    broken = faults.FAULTS["wrong_column"]("SELECT title FROM movies WHERE title = 'The Title'")
    assert broken == "SELECT title FROM movies WHERE title = 'The Title'".replace(
        "SELECT title", "SELECT name").replace("WHERE title", "WHERE name")


def test_ratings_the_table_is_not_mistaken_for_rating_the_column():
    assert faults.FAULTS["wrong_column"]("SELECT AVG(avg_rating) FROM ratings") is None


def test_candidate_faults_lists_only_the_ones_that_apply():
    sql = "SELECT COUNT(*) FROM movies;"
    assert faults.candidate_faults(sql) == {
        "wrong_table": "SELECT COUNT(*) FROM movie;",
        "syntax_error": "SELECT COUNT(*), FROM movies;",
    }


# --------------------------------------------------------------------- the cases
QUESTIONS = [
    {"question": "q1", "expected_sql": "SELECT COUNT(*) FROM movies"},
    {"question": "q2", "expected_sql": "SELECT COUNT(*) FROM directors"},
    {"question": "q3", "expected_sql": "SELECT 1"},
]


def test_a_case_is_kept_only_if_its_broken_query_really_fails():
    def run_query(sql):
        if sql == "SELECT COUNT(*) FROM movie":
            raise RuntimeError('relation "movie" does not exist')
        return [{"n": 1}]  # every other broken query "works", so it would prove nothing

    cases = rb.build_cases(QUESTIONS[:1], run_query)
    assert cases == [{
        "question": "q1", "fault": "wrong_table",
        "broken_sql": "SELECT COUNT(*) FROM movie", "expected_sql": "SELECT COUNT(*) FROM movies",
    }]


def _cases(n_per_fault):
    return [
        {"question": f"{fault}-{i}", "fault": fault, "broken_sql": "x", "expected_sql": "y"}
        for fault in ("wrong_column", "wrong_table", "missing_group_by", "syntax_error")
        for i in range(n_per_fault[fault])
    ]


def test_selection_is_balanced_across_fault_types_and_repeatable():
    cases = _cases(dict.fromkeys(faults.FAULTS, 10))
    picked = rb.select_cases(cases, 20)
    assert Counter(c["fault"] for c in picked) == dict.fromkeys(faults.FAULTS, 5)
    assert picked == rb.select_cases(cases, 20)


def test_selection_gives_a_scarce_fault_type_all_it_has_and_fills_up_from_the_rest():
    cases = _cases({**dict.fromkeys(faults.FAULTS, 10), "missing_group_by": 1})
    counts = Counter(c["fault"] for c in rb.select_cases(cases, 12))
    assert counts["missing_group_by"] == 1
    assert sum(counts.values()) == 12


def test_selecting_more_than_exist_returns_them_all():
    cases = _cases({"wrong_column": 2, "wrong_table": 1, "missing_group_by": 0, "syntax_error": 1})
    assert len(rb.select_cases(cases, 50)) == 4


# --------------------------------------------------------------------- the run
class FakeGraph:
    """Stands in for the compiled graph that starts at validate."""

    def __init__(self, outcome):
        self.outcome, self.seen = outcome, []

    def invoke(self, state):
        self.seen.append(state)
        return {**state, **self.outcome(state)}


def _patch(monkeypatch, tmp_path, run_query):
    (tmp_path / "q.json").write_text(json.dumps(QUESTIONS[:2]), encoding="utf-8")
    monkeypatch.setattr(rb, "QUESTIONS_PATH", tmp_path / "q.json")
    monkeypatch.setattr(rb, "run_query", run_query)
    monkeypatch.setattr(rb, "get_schema_text", lambda: "SCHEMA")


def _fixing_db(sql):
    if sql in ("SELECT COUNT(*) FROM movies", "SELECT COUNT(*) FROM directors"):
        return [{"n": 50}]
    raise RuntimeError("bad sql")


def test_run_starts_the_graph_at_validate_with_the_broken_query(monkeypatch, tmp_path):
    _patch(monkeypatch, tmp_path, _fixing_db)
    graph = FakeGraph(lambda s: {"generated_sql": s["generated_sql"].replace("movie ", "movies "),
                                 "query_result": [{"n": 50}], "retry_count": 1})
    df = rb.run(n=10, graph=graph)
    first = graph.seen[0]
    assert first["schema"] == "SCHEMA" and first["summarize"] is False
    assert first["generated_sql"] == df.loc[0, "broken_sql"]
    assert set(df["status"]) == {"correct"}
    assert (df["attempts"] == 1).all()
    assert set(df["fault"]) <= set(faults.FAULTS)


def test_by_default_run_builds_the_real_graph_starting_at_validate(monkeypatch, tmp_path):
    _patch(monkeypatch, tmp_path, _fixing_db)
    starts = []

    def fake_build_graph(start="analyze"):
        starts.append(start)
        return FakeGraph(lambda s: {"query_result": [{"n": 50}], "retry_count": 1})

    monkeypatch.setattr(rb, "build_graph", fake_build_graph)
    rb.run(n=2)
    assert starts == ["validate"]


def test_run_scores_with_the_same_rules_as_the_main_evaluation(monkeypatch, tmp_path):
    _patch(monkeypatch, tmp_path, _fixing_db)
    outcomes = iter([
        {"query_result": [{"n": 50}], "retry_count": 1},                          # correct
        {"query_result": [{"n": 7}], "retry_count": 2},                           # wrong_result
        {"query_result": None, "database_error": "bad", "retry_count": 3},        # sql_error
        {"query_result": None, "llm_error": "429", "retry_count": 3},             # llm_error
    ])
    graph = FakeGraph(lambda s: next(outcomes))
    df = rb.run(n=4, graph=graph)
    assert list(df["status"]) == ["correct", "wrong_result", "sql_error", "llm_error"]
    assert list(df["attempts"]) == [1, 2, 3, 3]


def test_a_crash_is_a_system_error_not_a_stopped_run(monkeypatch, tmp_path):
    _patch(monkeypatch, tmp_path, _fixing_db)

    def boom(state):
        raise RuntimeError("db down")

    df = rb.run(n=2, graph=FakeGraph(boom))
    assert set(df["status"]) == {"system_error"}
    assert "RuntimeError: db down" in df.loc[0, "error"]


# ------------------------------------------------------------------- the report
def _results(rows):
    base = {"question": "q", "fault": "wrong_column", "status": "correct", "attempts": 1,
            "model": "some/model", "date": "2026-01-01", "latency_s": 2.0,
            "broken_sql": "SELECT year FROM movies", "final_sql": "SELECT release_year FROM movies",
            "error": ""}
    return pd.DataFrame([{**base, **r} for r in rows])


def test_report_gives_the_recovery_rate_with_an_interval_and_the_other_outcomes():
    df = _results([
        {"question": "a"},
        {"question": "b", "attempts": 2},
        {"question": "c", "fault": "wrong_table", "status": "wrong_result"},
        {"question": "d", "fault": "wrong_table", "status": "sql_error", "attempts": 3,
         "final_sql": "", "error": "relation does not exist"},
        {"question": "e", "status": "llm_error", "final_sql": "", "error": "429"},
    ])
    text = rb.report(df)
    assert "`some/model` · 2026-01-01 · 5 injected faults" in text
    assert "| Recovered with the correct result | **2/4 (50%)**, 95% CI 15%-85% |" in text
    assert "| Ran, but returned different rows | 1 |" in text
    assert "| Still failing after the last attempt | 1 |" in text
    assert "| Not scored (LLM or system error) | 1 |" in text
    assert "| Attempts used by recovered cases (mean) | 1.5 |" in text
    assert "| wrong_column | 2 | 2/2 |" in text      # llm_error is left out of the scored cases
    assert "| wrong_table | 2 | 0/2 |" in text
    assert "synthetic" in text                          # the caveat is part of the report


def test_report_lists_the_cases_that_were_not_recovered():
    df = _results([
        {"question": "ok"},
        {"question": "bad", "status": "sql_error", "attempts": 3, "final_sql": "SELECT 1 |x",
         "error": "relation does not exist"},
    ])
    text = rb.report(df)
    assert "| bad | wrong_column | sql_error | `SELECT 1 \\|x` |" in text
    assert "| ok |" not in text


def test_report_when_nothing_could_be_scored():
    text = rb.report(_results([{"status": "llm_error", "final_sql": "", "error": "401"}]))
    assert "No case could be scored" in text


# ---------------------------------------------------- against the real database
def test_the_faults_really_break_the_gold_queries_on_the_real_database():
    import db
    from evaluation import evaluate

    try:
        with db.get_engine().connect():
            pass
    except Exception:
        pytest.skip("PostgreSQL is not reachable")

    questions = json.loads(evaluate.QUESTIONS_PATH.read_text(encoding="utf-8"))
    cases = rb.build_cases(questions, db.run_query)

    assert {c["fault"] for c in cases} == set(faults.FAULTS)   # every fault type is usable
    assert len(cases) >= 20                                     # enough to draw a sample from
    for case in cases[:10]:                                     # build_cases already checked all
        with pytest.raises(Exception):  # noqa: B017 - any database error will do
            db.run_query(case["broken_sql"])
        assert db.run_query(case["expected_sql"]) is not None
