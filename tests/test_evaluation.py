"""The evaluation scoring rules (pure functions, no database or LLM)."""
from __future__ import annotations

import json
from decimal import Decimal

import pandas as pd
import pytest

from evaluation import evaluate
from evaluation.evaluate import (
    classify,
    classify_out_of_scope,
    mismatch_type,
    report,
    rows_match,
    summarize,
    wilson_interval,
)

GOLD = [
    {"title": "Inception", "rating": Decimal("8.8")},
    {"title": "Memento", "rating": Decimal("8.4")},
]


def test_same_rows_in_any_order_match():
    assert rows_match(GOLD, list(reversed(GOLD)))


def test_column_names_order_case_and_number_format_are_ignored():
    predicted = [{"r": 8.8, "t": "inception"}, {"r": 8.40, "t": " MEMENTO "}]
    assert rows_match(GOLD, predicted)


@pytest.mark.parametrize(
    "predicted",
    [
        GOLD[:1],  # missing a row
        GOLD + [{"title": "Tenet", "rating": Decimal("7.3")}],  # extra row
        [{"title": r["title"]} for r in GOLD],  # missing a column
        [{**r, "year": 2010} for r in GOLD],  # extra column
        [{"title": "Inception", "rating": Decimal("8.8")}] * 2,  # duplicate instead of second row
    ],
)
def test_different_results_do_not_match(predicted):
    assert not rows_match(GOLD, predicted)


def test_dumping_a_table_does_not_match_a_count():
    assert not rows_match([{"count": 50}], [{"title": f"m{i}"} for i in range(50)])


def test_classify():
    assert classify({"query_result": GOLD}, GOLD) == "correct"
    assert classify({"query_result": GOLD[:1]}, GOLD) == "wrong_result"
    assert classify({"query_result": None, "database_error": "boom"}, GOLD) == "sql_error"
    assert classify({"query_result": None, "llm_error": "429"}, GOLD) == "llm_error"


def test_wilson_interval():
    assert wilson_interval(0, 0) == (0.0, 0.0)
    low, high = wilson_interval(19, 38)
    assert 0.34 < low < 0.36 and 0.64 < high < 0.66
    assert wilson_interval(38, 38)[1] == pytest.approx(1.0)


def test_api_failures_are_left_out_of_the_accuracy():
    df = pd.DataFrame({
        "status": ["correct", "correct", "wrong_result", "llm_error", "llm_error"],
        "retries": [0, 2, 0, 3, 3],
        "latency_s": [1.0, 2.0, 1.0, 0.5, 0.5],
    })
    s = summarize(df)
    assert (s["total"], s["scored"], s["not_scored"]) == (5, 3, 2)
    assert (s["correct"], s["first_try"], s["executed"]) == (2, 1, 3)


@pytest.mark.parametrize(
    ("predicted", "expected"),
    [
        ([{**r, "year": 2010} for r in GOLD], "extra column"),
        ([{"t": r["title"]} for r in GOLD], "missing column"),
        (GOLD[:1], "different rows"),
        ([], "different rows"),
        ([{"title": "Tenet", "rating": Decimal("7.3")}] * 2, "different rows"),
    ],
)
def test_mismatch_type(predicted, expected):
    assert mismatch_type(GOLD, predicted) == expected


def test_report_says_why_results_are_wrong():
    df = pd.DataFrame({
        "question": ["a", "b", "c"],
        "difficulty": ["easy"] * 3,
        "category": ["basic"] * 3,
        "status": ["correct", "wrong_result", "wrong_result"],
        "mismatch": ["", "extra column", "different rows"],
        "model": ["some/model"] * 3,
        "date": ["2026-01-01"] * 3,
        "retries": [0, 0, 0],
        "latency_s": [1.0, 1.0, 1.0],
        "generated_sql": ["SELECT 1", "SELECT 2", "SELECT 3"],
        "error": ["", "", ""],
    })
    text = report(df)
    assert "`some/model` · 2026-01-01" in text
    assert "| 2 (extra column: 1, different rows: 1) |" in text
    assert "wrong_result (extra column)" in text


def test_rescore_uses_saved_sql_and_the_current_scoring(tmp_path, monkeypatch):
    questions = [{"question": "q1", "expected_sql": "GOLD1"},
                 {"question": "q2", "expected_sql": "GOLD2"},
                 {"question": "q3", "expected_sql": "GOLD3"}]
    (tmp_path / "q.json").write_text(json.dumps(questions), encoding="utf-8")
    pd.DataFrame({
        "question": ["q1", "q2", "q3"],
        "difficulty": ["easy"] * 3,
        "category": ["basic"] * 3,
        "status": ["wrong_result", "correct", "llm_error"],  # stale statuses on purpose
        "model": ["old/model"] * 3,
        "date": ["2026-01-01"] * 3,
        "retries": [0, 0, 3],
        "latency_s": [1.0, 1.0, 0.5],
        "generated_sql": ["GEN1", "GEN2", ""],
        "error": ["", "", "429"],
    }).to_csv(tmp_path / "r.csv", index=False)
    results = {
        "GOLD1": [{"title": "A"}], "GEN1": [{"title": "A"}],                  # now matches
        "GOLD2": [{"title": "A"}], "GEN2": [{"title": "A", "year": 1999}],    # extra column
    }
    monkeypatch.setattr(evaluate, "CSV_PATH", tmp_path / "r.csv")
    monkeypatch.setattr(evaluate, "QUESTIONS_PATH", tmp_path / "q.json")
    monkeypatch.setattr(evaluate, "run_query", lambda sql: results[sql])

    df = evaluate.rescore()
    assert list(df["status"]) == ["correct", "wrong_result", "llm_error"]
    assert list(df["mismatch"]) == ["", "extra column", ""]
    assert set(df["model"]) == {"old/model"}  # the model that produced the run, not today's


# ------------------------------------------------- out-of-scope (guardrail) questions
def _frame(rows: list[dict]) -> pd.DataFrame:
    """A results frame; each row needs question/kind/status, the rest gets defaults."""
    defaults = {"difficulty": "easy", "category": "basic", "mismatch": "", "model": "m",
                "date": "2026-01-01", "retries": 0, "latency_s": 1.0, "generated_sql": "",
                "error": ""}
    return pd.DataFrame([{**defaults, **r} for r in rows])


def test_a_refusal_on_an_in_scope_question_is_its_own_status():
    assert classify({"out_of_scope": True, "query_result": None}, GOLD) == "refused"


def test_out_of_scope_questions_are_classified_by_whether_the_agent_refused():
    assert classify_out_of_scope({"out_of_scope": True}) == "refused"
    assert classify_out_of_scope({"generated_sql": "SELECT 1", "query_result": [{"x": 1}]}) \
        == "not_refused"
    assert classify_out_of_scope({"generated_sql": "SELECT 1", "validation_error": "no"}) \
        == "not_refused"
    assert classify_out_of_scope({"llm_error": "429"}) == "llm_error"


def test_out_of_scope_rows_do_not_change_the_in_scope_numbers():
    df = _frame([
        {"question": "a", "kind": "in_scope", "status": "correct"},
        {"question": "b", "kind": "in_scope", "status": "refused"},
        {"question": "c", "kind": "out_of_scope", "status": "refused", "category": "off_topic"},
        {"question": "d", "kind": "out_of_scope", "status": "not_refused", "category": "off_topic"},
        {"question": "e", "kind": "out_of_scope", "status": "llm_error", "category": "off_topic"},
    ])
    s = summarize(df)
    assert (s["total"], s["scored"], s["correct"], s["executed"]) == (2, 2, 1, 1)
    assert s["false_refusals"] == 1
    assert (s["oos_total"], s["oos_scored"], s["oos_refused"]) == (3, 2, 1)


def test_summarize_without_a_kind_column_treats_everything_as_in_scope():
    df = pd.DataFrame({"status": ["correct", "wrong_result"], "retries": [0, 0],
                       "latency_s": [1.0, 1.0]})
    s = summarize(df)
    assert (s["total"], s["oos_total"], s["false_refusals"]) == (2, 0, 0)


def test_report_covers_refusals_without_mixing_them_into_the_group_tables():
    df = _frame([
        {"question": "a", "kind": "in_scope", "status": "correct"},
        {"question": "b", "kind": "in_scope", "status": "refused"},
        {"question": "weather?", "kind": "out_of_scope", "status": "refused",
         "category": "off_topic"},
        {"question": "oscars?", "kind": "out_of_scope", "status": "not_refused",
         "category": "not_in_schema", "generated_sql": "SELECT title FROM movies"},
    ])
    text = report(df)
    assert "| Out-of-scope questions refused | **1/2 (50%)**" in text
    assert "| In-scope questions wrongly refused | 1 |" in text
    assert "| off_topic |" not in text and "| not_in_schema |" not in text  # group tables
    assert "oscars? *(out of scope)* | not_refused | `SELECT title FROM movies`" in text
    assert "| b | refused | `answered OUT_OF_SCOPE` |" in text
    assert "weather?" not in text  # correctly refused, so not a failure


def test_report_without_out_of_scope_rows_has_no_refusal_lines():
    df = _frame([{"question": "a", "kind": "in_scope", "status": "correct"}])
    text = report(df)
    assert "Out-of-scope" not in text and "wrongly refused" not in text


def _patch_run(tmp_path, monkeypatch, agent):
    (tmp_path / "q.json").write_text(json.dumps([
        {"question": "q1", "expected_sql": "G", "difficulty": "easy", "category": "basic"},
        {"question": "q2", "expected_sql": "G", "difficulty": "easy", "category": "basic"},
    ]), encoding="utf-8")
    (tmp_path / "o.json").write_text(json.dumps([
        {"question": "weather?", "category": "off_topic"},
    ]), encoding="utf-8")
    monkeypatch.setattr(evaluate, "QUESTIONS_PATH", tmp_path / "q.json")
    monkeypatch.setattr(evaluate, "OUT_OF_SCOPE_PATH", tmp_path / "o.json")
    monkeypatch.setattr(evaluate, "run_query", lambda sql: [{"n": 1}])
    monkeypatch.setattr(evaluate, "answer_question", agent)


def _agent(question, summarize):
    assert summarize is False
    if question == "weather?":
        return {"out_of_scope": True, "generated_sql": "", "retry_count": 0}
    return {"query_result": [{"n": 1}], "generated_sql": "SELECT 1", "retry_count": 0}


def test_run_asks_in_scope_then_out_of_scope_questions(tmp_path, monkeypatch):
    _patch_run(tmp_path, monkeypatch, _agent)
    df = evaluate.run()
    assert list(df["question"]) == ["q1", "q2", "weather?"]
    assert list(df["kind"]) == ["in_scope", "in_scope", "out_of_scope"]
    assert list(df["status"]) == ["correct", "correct", "refused"]
    assert df.loc[2, "category"] == "off_topic"


def test_a_limited_run_skips_the_out_of_scope_questions(tmp_path, monkeypatch):
    _patch_run(tmp_path, monkeypatch, _agent)
    df = evaluate.run(limit=1)
    assert list(df["question"]) == ["q1"]


def test_a_crash_on_an_out_of_scope_question_is_a_system_error(tmp_path, monkeypatch):
    def agent(question, summarize):
        if question == "weather?":
            raise RuntimeError("boom")
        return _agent(question, summarize)

    _patch_run(tmp_path, monkeypatch, agent)
    df = evaluate.run()
    assert df.loc[2, "status"] == "system_error"
    assert "RuntimeError: boom" in df.loc[2, "error"]


def test_rescore_keeps_the_stored_status_of_out_of_scope_rows(tmp_path, monkeypatch):
    (tmp_path / "q.json").write_text(
        json.dumps([{"question": "q1", "expected_sql": "GOLD1"}]), encoding="utf-8")
    pd.DataFrame({
        "question": ["q1", "weather?", "oscars?"],
        "kind": ["in_scope", "out_of_scope", "out_of_scope"],
        "difficulty": ["easy", None, None],
        "category": ["basic", "off_topic", "not_in_schema"],
        "status": ["wrong_result", "refused", "not_refused"],
        "model": ["m"] * 3,
        "date": ["2026-01-01"] * 3,
        "retries": [0, 0, 0],
        "latency_s": [1.0, 1.0, 1.0],
        "generated_sql": ["GEN1", "", "SELECT title FROM movies"],
        "error": ["", "", ""],
    }).to_csv(tmp_path / "r.csv", index=False)
    monkeypatch.setattr(evaluate, "CSV_PATH", tmp_path / "r.csv")
    monkeypatch.setattr(evaluate, "QUESTIONS_PATH", tmp_path / "q.json")
    monkeypatch.setattr(evaluate, "run_query", lambda sql: [{"title": "A"}])

    df = evaluate.rescore()
    assert list(df["status"]) == ["correct", "refused", "not_refused"]


def test_out_of_scope_question_file_is_well_formed():
    items = json.loads(evaluate.OUT_OF_SCOPE_PATH.read_text(encoding="utf-8"))
    in_scope = {q["question"] for q in json.loads(evaluate.QUESTIONS_PATH.read_text("utf-8"))}
    questions = [i["question"] for i in items]
    assert len(items) >= 10
    assert len(set(questions)) == len(questions)
    assert not set(questions) & in_scope
    assert {i["category"] for i in items} <= {"off_topic", "not_in_schema", "unsafe"}
    assert all(set(i) == {"question", "category"} for i in items)
