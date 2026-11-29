"""The evaluation scoring rules (pure functions, no database or LLM)."""
from __future__ import annotations

from decimal import Decimal

import pandas as pd
import pytest

from evaluation.evaluate import classify, rows_match, summarize, wilson_interval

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
