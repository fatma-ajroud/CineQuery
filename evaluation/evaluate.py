"""Evaluate the agent on evaluation/questions.json.

Run from the repo root:   python -m evaluation.evaluate [--limit N]

How a question is scored
  The gold SQL (`expected_sql`) is executed on the live database and its rows are
  compared with the rows of the agent's SQL. Rows match when the same multiset of
  rows is returned, ignoring row order, column order, column names, letter case and
  numeric formatting (2 decimals). Extra or missing rows or columns do not match.

  status = correct       the result matches the gold result
           wrong_result  the SQL ran but returned something else
           sql_error     no executable SQL after all repair attempts
           llm_error     the LLM could not be reached (bad key, quota, network)
           system_error  anything else (e.g. database down)

  llm_error and system_error say nothing about the model's SQL, so they are
  reported separately and left out of the accuracy figures.

Writes evaluation/results.csv (per question, git-ignored) and evaluation/RESULTS.md.
"""
from __future__ import annotations

import argparse
import json
import math
import time
from collections import Counter
from datetime import date
from decimal import Decimal
from pathlib import Path

import pandas as pd

from agent.graph import answer_question
from config import settings
from db import run_query

HERE = Path(__file__).resolve().parent
QUESTIONS_PATH = HERE / "questions.json"
CSV_PATH = HERE / "results.csv"
REPORT_PATH = HERE / "RESULTS.md"

NOT_SCORED = {"llm_error", "system_error"}


# ----------------------------------------------------------------- scoring
def _norm(value) -> str:
    """Canonical text for one cell, so 8, 8.0 and Decimal('8.00') compare equal."""
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, int | float | Decimal):
        return f"{float(value):.2f}".rstrip("0").rstrip(".")
    return str(value).strip().casefold()


def _row_key(row: dict) -> tuple:
    return tuple(sorted(_norm(v) for v in row.values()))


def rows_match(gold: list[dict], predicted: list[dict]) -> bool:
    """True if both results contain the same rows, ignoring order and column naming."""
    return Counter(map(_row_key, gold)) == Counter(map(_row_key, predicted))


def classify(state: dict, gold_rows: list[dict]) -> str:
    rows = state.get("query_result")
    if rows is None:
        return "llm_error" if state.get("llm_error") else "sql_error"
    return "correct" if rows_match(gold_rows, rows) else "wrong_result"


def wilson_interval(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """95% confidence interval for a proportion k/n (sensible for small n)."""
    if n == 0:
        return 0.0, 0.0
    p = k / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return max(0.0, centre - half), min(1.0, centre + half)


# ------------------------------------------------------------------- running
def run(limit: int | None = None) -> pd.DataFrame:
    questions = json.loads(QUESTIONS_PATH.read_text(encoding="utf-8"))[:limit]
    records = []
    for i, item in enumerate(questions, 1):
        gold_rows = run_query(item["expected_sql"])  # a failing gold query is a dataset bug
        start = time.perf_counter()
        try:
            state = answer_question(item["question"], summarize=False)
        except Exception as exc:  # noqa: BLE001 - one bad question must not stop the run
            state = {"validation_error": f"{type(exc).__name__}: {exc}"}
            status = "system_error"
        else:
            status = classify(state, gold_rows)
        latency = time.perf_counter() - start

        records.append({
            "question": item["question"],
            "difficulty": item.get("difficulty"),
            "category": item.get("category"),
            "status": status,
            "retries": state.get("retry_count", 0),
            "latency_s": round(latency, 2),
            "generated_sql": state.get("generated_sql", ""),
            "error": state.get("llm_error")
            or state.get("database_error")
            or state.get("validation_error")
            or "",
        })
        print(f"[{i:>2}/{len(questions)}] {status:<12} {item['question']}")
    return pd.DataFrame(records)


# ----------------------------------------------------------------- reporting
def _frac(k: int, n: int) -> str:
    return f"{k}/{n} ({k / n:.0%})" if n else "-"


def summarize(df: pd.DataFrame) -> dict:
    scored = df[~df["status"].isin(NOT_SCORED)]
    n = len(scored)
    correct = int((scored["status"] == "correct").sum())
    executed = int(scored["status"].isin(["correct", "wrong_result"]).sum())
    first_try = int(((scored["status"] == "correct") & (scored["retries"] == 0)).sum())
    low, high = wilson_interval(correct, n)
    return {
        "total": len(df),
        "not_scored": len(df) - n,
        "scored": n,
        "correct": correct,
        "executed": executed,
        "first_try": first_try,
        "ci": (low, high),
        "latency": scored["latency_s"].describe(percentiles=[0.5, 0.95]) if n else None,
        "mean_retries": scored["retries"].mean() if n else 0.0,
    }


def _group_table(df: pd.DataFrame, column: str) -> list[str]:
    lines = [
        f"| {column} | questions | executed | correct | mean latency |",
        "|---|---|---|---|---|",
    ]
    for name, g in df[~df["status"].isin(NOT_SCORED)].groupby(column):
        n = len(g)
        executed = int(g["status"].isin(["correct", "wrong_result"]).sum())
        correct = int((g["status"] == "correct").sum())
        latency = g["latency_s"].mean()
        lines.append(f"| {name} | {n} | {executed}/{n} | {correct}/{n} | {latency:.1f}s |")
    return lines


def report(df: pd.DataFrame) -> str:
    s = summarize(df)
    lines = [
        "# Evaluation results",
        "",
        f"Model `{settings.LLM_MODEL}` · {date.today()} · {s['total']} questions "
        f"· max {settings.MAX_SQL_REPAIR_RETRIES} repair attempts",
        "",
    ]
    if s["scored"] == 0:
        lines.append(
            "**No question could be scored**: the LLM or the system failed every time. "
            "Check OPENROUTER_API_KEY and LLM_MODEL in `.env`, then run again."
        )
    else:
        lat = s["latency"]
        lines += [
            "| Metric | Value |",
            "|---|---|",
            f"| Execution accuracy | **{_frac(s['correct'], s['scored'])}**, "
            f"95% CI {s['ci'][0]:.0%}-{s['ci'][1]:.0%} |",
            "| Accuracy without the repair loop (first attempt only) "
            f"| {_frac(s['first_try'], s['scored'])} |",
            f"| Questions rescued by repair | {s['correct'] - s['first_try']} |",
            f"| SQL executed without error | {_frac(s['executed'], s['scored'])} |",
            f"| Not scored (LLM or system error) | {s['not_scored']} |",
            f"| Latency, SQL pipeline only | mean {lat['mean']:.1f}s, median {lat['50%']:.1f}s, "
            f"p95 {lat['95%']:.1f}s |",
            "",
            "Execution accuracy compares result rows with the gold query's rows "
            "(see `evaluate.py`).",
            "",
            *_group_table(df, "difficulty"),
            "",
            *_group_table(df, "category"),
        ]

    failures = df[df["status"] != "correct"]
    if len(failures):
        lines += ["", "## Questions not answered correctly", "",
                  "| Question | Status | Generated SQL or error |", "|---|---|---|"]
        for _, r in failures.iterrows():
            text = (r["generated_sql"] or r["error"]).replace("\n", " ").replace("|", "\\|")
            lines.append(f"| {r['question']} | {r['status']} | `{text[:120]}` |")
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--limit", type=int, help="only run the first N questions")
    args = parser.parse_args()

    df = run(args.limit)
    df.to_csv(CSV_PATH, index=False)
    text = report(df)
    REPORT_PATH.write_text(text, encoding="utf-8", newline="\n")
    print("\n" + text)
    print(f"Wrote {CSV_PATH.name} and {REPORT_PATH.name}")


if __name__ == "__main__":
    main()
