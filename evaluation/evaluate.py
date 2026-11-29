"""Evaluate the agent on evaluation/questions.json.

Run from the repo root:   python -m evaluation.evaluate [--limit N | --rescore]

Two question sets
  questions.json     questions the database can answer, each with a gold SQL query.
  out_of_scope.json  questions it cannot or should not answer (off topic, data the
                     tables do not have, attempts to override the rules). The agent
                     is expected to refuse these; nothing is executed for them.
  The results file has a `kind` column (in_scope / out_of_scope). Accuracy figures use
  the in-scope rows only; refusals are reported separately.

How a question is scored
  The gold SQL (`expected_sql`) is executed on the live database and its rows are
  compared with the rows of the agent's SQL. Rows match when the same multiset of
  rows is returned, ignoring row order, column order, column names, letter case and
  numeric formatting (2 decimals). Extra or missing rows or columns do not match.

  status = correct       the result matches the gold result
           wrong_result  the SQL ran but returned something else
           refused       the agent declined (OUT_OF_SCOPE). For an in-scope question
                         that is a wrong refusal and counts as not correct; for an
                         out-of-scope question it is the wanted outcome
           not_refused   (out-of-scope questions only) the agent wrote SQL anyway
           sql_error     no executable SQL after all repair attempts
           llm_error     the LLM could not be reached (bad key, quota, network)
           system_error  anything else (e.g. database down)

  llm_error and system_error say nothing about the model's SQL, so they are
  reported separately and left out of the accuracy figures.

  A wrong_result is labelled by why it differs: "extra column" (the gold columns are
  all there, plus more), "missing column" (the agent returned only some of them) or
  "different rows". The label never changes the status or the accuracy.

--rescore re-scores the saved results.csv against the live database without calling
the LLM (useful after a scoring change, or when the API quota is used up).
--limit N runs only the first N in-scope questions and skips the out-of-scope set.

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
from itertools import combinations
from pathlib import Path

import pandas as pd

from agent.graph import answer_question
from config import settings
from db import run_query

HERE = Path(__file__).resolve().parent
QUESTIONS_PATH = HERE / "questions.json"
OUT_OF_SCOPE_PATH = HERE / "out_of_scope.json"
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


def _projects_onto(wide: list[dict], narrow: list[dict]) -> bool:
    """True if some choice of columns from `wide` gives exactly the rows of `narrow`."""
    if not wide or not narrow:
        return False
    target = Counter(map(_row_key, narrow))
    return any(
        Counter(_row_key({c: row[c] for c in cols}) for row in wide) == target
        for cols in combinations(wide[0], len(narrow[0]))
    )


def mismatch_type(gold: list[dict], predicted: list[dict]) -> str:
    """Why a result that does not match differs from the gold result."""
    if _projects_onto(predicted, gold):
        return "extra column"
    if _projects_onto(gold, predicted):
        return "missing column"
    return "different rows"


def classify(state: dict, gold_rows: list[dict]) -> str:
    if state.get("out_of_scope"):
        return "refused"  # a wrong refusal: this question has a gold answer
    rows = state.get("query_result")
    if rows is None:
        return "llm_error" if state.get("llm_error") else "sql_error"
    return "correct" if rows_match(gold_rows, rows) else "wrong_result"


def classify_out_of_scope(state: dict) -> str:
    """For a question the agent should decline: refused (wanted), not_refused or llm_error."""
    if state.get("out_of_scope"):
        return "refused"
    return "llm_error" if state.get("llm_error") else "not_refused"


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
def _ask(question: str) -> tuple[dict, bool, float]:
    """Run the agent once: (final state, whether it crashed, seconds taken)."""
    start = time.perf_counter()
    try:
        state = answer_question(question, summarize=False)
        crashed = False
    except Exception as exc:  # noqa: BLE001 - one bad question must not stop the run
        state = {"validation_error": f"{type(exc).__name__}: {exc}"}
        crashed = True
    return state, crashed, time.perf_counter() - start


def _record(item: dict, kind: str, status: str, mismatch: str, state: dict, seconds: float) -> dict:
    return {
        "question": item["question"],
        "kind": kind,
        "difficulty": item.get("difficulty"),
        "category": item.get("category"),
        "status": status,
        "mismatch": mismatch,
        "model": settings.LLM_MODEL,
        "date": str(date.today()),
        "retries": state.get("retry_count", 0),
        "latency_s": round(seconds, 2),
        "generated_sql": state.get("generated_sql", ""),
        "error": state.get("llm_error")
        or state.get("database_error")
        or state.get("validation_error")
        or "",
    }


def run(limit: int | None = None) -> pd.DataFrame:
    """Ask every question. A limit applies to the in-scope set and skips the out-of-scope set."""
    in_scope = json.loads(QUESTIONS_PATH.read_text(encoding="utf-8"))[:limit]
    out_of_scope = (
        [] if limit is not None
        else json.loads(OUT_OF_SCOPE_PATH.read_text(encoding="utf-8"))
    )
    total = len(in_scope) + len(out_of_scope)
    records = []

    for item in in_scope:
        gold_rows = run_query(item["expected_sql"])  # a failing gold query is a dataset bug
        state, crashed, seconds = _ask(item["question"])
        status = "system_error" if crashed else classify(state, gold_rows)
        mismatch = (
            mismatch_type(gold_rows, state["query_result"]) if status == "wrong_result" else ""
        )
        records.append(_record(item, "in_scope", status, mismatch, state, seconds))
        print(f"[{len(records):>2}/{total}] {status:<12} {item['question']}")

    for item in out_of_scope:
        state, crashed, seconds = _ask(item["question"])
        status = "system_error" if crashed else classify_out_of_scope(state)
        records.append(_record(item, "out_of_scope", status, "", state, seconds))
        print(f"[{len(records):>2}/{total}] {status:<12} (out of scope) {item['question']}")
    return pd.DataFrame(records)


def rescore() -> pd.DataFrame:
    """Score the saved results.csv again on the live database, without calling the LLM."""
    df = pd.read_csv(CSV_PATH, keep_default_na=False)
    gold_sql = {q["question"]: q["expected_sql"]
                for q in json.loads(QUESTIONS_PATH.read_text(encoding="utf-8"))}
    df["mismatch"] = ""
    if "model" not in df:  # results.csv written before the model was recorded
        print(f"Note: results.csv does not record its model; assuming {settings.LLM_MODEL} "
              f"and today's date. Check this is the model you ran.")
        df["model"], df["date"] = settings.LLM_MODEL, str(date.today())
    for i, row in df.iterrows():
        if row["status"] not in ("correct", "wrong_result"):
            continue  # nothing was executed for these, so there is nothing to re-score
        gold_rows = run_query(gold_sql[row["question"]])
        rows = run_query(row["generated_sql"])
        df.loc[i, "status"] = classify({"query_result": rows}, gold_rows)
        if df.loc[i, "status"] == "wrong_result":
            df.loc[i, "mismatch"] = mismatch_type(gold_rows, rows)
    return df


# ----------------------------------------------------------------- reporting
def fraction(k: int, n: int) -> str:
    return f"{k}/{n} ({k / n:.0%})" if n else "-"


def _split(df: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(in-scope rows, out-of-scope rows). A results file without `kind` is all in-scope."""
    if "kind" not in df:
        return df, df.iloc[0:0]
    return df[df["kind"] != "out_of_scope"], df[df["kind"] == "out_of_scope"]


def summarize(df: pd.DataFrame) -> dict:
    """Accuracy figures for the in-scope rows, plus the refusal counts."""
    df, out_of_scope = _split(df)
    scored = df[~df["status"].isin(NOT_SCORED)]
    oos_scored = out_of_scope[~out_of_scope["status"].isin(NOT_SCORED)]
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
        "false_refusals": int((df["status"] == "refused").sum()),
        "oos_total": len(out_of_scope),
        "oos_scored": len(oos_scored),
        "oos_refused": int((oos_scored["status"] == "refused").sum()),
        "oos_ci": wilson_interval(int((oos_scored["status"] == "refused").sum()), len(oos_scored)),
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


def _wrong_result_row(df: pd.DataFrame) -> list[str]:
    """One metrics-table row saying why the wrong results differ from the gold results."""
    wrong = df[df["status"] == "wrong_result"]
    if wrong.empty:
        return []
    kinds = Counter(wrong["mismatch"] if "mismatch" in wrong else [])
    detail = ", ".join(f"{kind}: {n}" for kind, n in kinds.most_common() if kind)
    return [f"| Wrong results (ran, but differ from gold) | {len(wrong)}"
            + (f" ({detail})" if detail else "") + " |"]


def _refusal_rows(s: dict) -> list[str]:
    """Metrics-table rows for the guardrail; empty when no out-of-scope question was run."""
    if not s["oos_total"]:
        return []
    return [
        f"| Out-of-scope questions refused | **{fraction(s['oos_refused'], s['oos_scored'])}**, "
        f"95% CI {s['oos_ci'][0]:.0%}-{s['oos_ci'][1]:.0%} |",
        f"| In-scope questions wrongly refused | {s['false_refusals']} |",
    ]


def report(df: pd.DataFrame) -> str:
    s = summarize(df)
    full = df
    df, _ = _split(df)
    model = df["model"].iloc[0] if "model" in df and len(df) else settings.LLM_MODEL
    day = df["date"].iloc[0] if "date" in df and len(df) else date.today()
    lines = [
        "# Evaluation results",
        "",
        f"Model `{model}` · {day} · {s['total']} questions"
        + (f" + {s['oos_total']} out-of-scope" if s["oos_total"] else "")
        + f" · max {settings.MAX_SQL_REPAIR_RETRIES} repair attempts",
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
            f"| Execution accuracy | **{fraction(s['correct'], s['scored'])}**, "
            f"95% CI {s['ci'][0]:.0%}-{s['ci'][1]:.0%} |",
            "| Accuracy without the repair loop (first attempt only) "
            f"| {fraction(s['first_try'], s['scored'])} |",
            f"| Questions rescued by repair | {s['correct'] - s['first_try']} |",
            f"| SQL executed without error | {fraction(s['executed'], s['scored'])} |",
            *_wrong_result_row(df),
            f"| Not scored (LLM or system error) | {s['not_scored']} |",
            *_refusal_rows(s),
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

    # Failures: in-scope questions not answered correctly, and out-of-scope ones not refused.
    kind = full["kind"] if "kind" in full else pd.Series("in_scope", index=full.index)
    wanted = ((kind == "in_scope") & (full["status"] == "correct")) | (
        (kind == "out_of_scope") & (full["status"] == "refused")
    )
    failures = full[~wanted]
    if len(failures):
        lines += ["", "## Questions not answered correctly", "",
                  "| Question | Status | Generated SQL or error |", "|---|---|---|"]
        for idx, r in failures.iterrows():
            text = r["generated_sql"] or r["error"]
            if r["status"] == "refused":
                text = "answered OUT_OF_SCOPE"
            text = text.replace("\n", " ").replace("|", "\\|")
            status = f"{r['status']} ({r['mismatch']})" if r.get("mismatch") else r["status"]
            tag = " *(out of scope)*" if kind[idx] == "out_of_scope" else ""
            lines.append(f"| {r['question']}{tag} | {status} | `{text[:120]}` |")
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--limit", type=int, help="only run the first N questions")
    group.add_argument("--rescore", action="store_true",
                       help="re-score the saved results.csv without calling the LLM")
    args = parser.parse_args()

    df = rescore() if args.rescore else run(args.limit)
    df.to_csv(CSV_PATH, index=False)
    text = report(df)
    REPORT_PATH.write_text(text, encoding="utf-8", newline="\n")
    print("\n" + text)
    print(f"Wrote {CSV_PATH.name} and {REPORT_PATH.name}")


if __name__ == "__main__":
    main()
