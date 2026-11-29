"""Measure the repair loop on its own, with the real model.

Run from the repo root:   python -m evaluation.repair_benchmark [--n 20]

Why this exists
  The repair loop only runs when a query fails to validate or to execute. A model that
  writes valid SQL for every evaluation question (as in the main evaluation) never uses
  it, so that evaluation cannot say whether the loop helps. This benchmark makes the
  failures happen on purpose:

    1. take a gold query from questions.json;
    2. inject one realistic mistake (see faults.py): a guessed column name, a singular
       table name, a missing GROUP BY, a trailing comma;
    3. keep it only if it really fails on the live database;
    4. start the real agent graph at the validate step with that broken query, so the
       real repair prompt, the real model and the real retry limit do the rest;
    5. score the final result against the gold result with the same strict rule as the
       main evaluation.

  Without the repair loop every case would fail, by construction, so the recovery rate
  is the loop's benefit on this kind of mistake. The mistakes are synthetic: they show
  how well the model fixes a given error message, not how often it makes one.

  Cost: at least one LLM request per case (the repair itself), at most
  MAX_SQL_REPAIR_RETRIES. Cases are drawn evenly from the four fault types.

Writes evaluation/repair_results.csv (git-ignored) and evaluation/REPAIR_RESULTS.md.
"""
from __future__ import annotations

import argparse
import json
import random
import time
from datetime import date
from pathlib import Path

import pandas as pd

from agent.graph import build_graph
from agent.state import new_state
from config import settings
from db import get_schema_text, run_query
from evaluation import faults
from evaluation.evaluate import NOT_SCORED, classify, fraction, wilson_interval

HERE = Path(__file__).resolve().parent
QUESTIONS_PATH = HERE / "questions.json"
CSV_PATH = HERE / "repair_results.csv"
REPORT_PATH = HERE / "REPAIR_RESULTS.md"

SEED = 0  # fixed, so the same cases are drawn every time


# ------------------------------------------------------------------------ cases
def build_cases(questions: list[dict], run) -> list[dict]:
    """Every (question, fault) pair whose broken query really fails when `run` executes it."""
    cases = []
    for item in questions:
        for fault, broken in faults.candidate_faults(item["expected_sql"]).items():
            try:
                run(broken)
            except Exception:  # noqa: BLE001 - a database error is exactly what we want
                cases.append({
                    "question": item["question"], "fault": fault,
                    "broken_sql": broken, "expected_sql": item["expected_sql"],
                })
    return cases


def select_cases(cases: list[dict], n: int) -> list[dict]:
    """Up to n cases, taken in turn from each fault type so every type is represented."""
    rng = random.Random(SEED)
    queues = []
    for fault in faults.FAULTS:
        group = [c for c in cases if c["fault"] == fault]
        rng.shuffle(group)
        queues.append(group)

    picked: list[dict] = []
    while len(picked) < n and any(queues):
        for queue in queues:
            if queue and len(picked) < n:
                picked.append(queue.pop())
    return picked


# ---------------------------------------------------------------------- running
def _solve(case: dict, graph, schema: str) -> dict:
    gold_rows = run_query(case["expected_sql"])
    state = new_state(case["question"], summarize=False)
    state.update(schema=schema, generated_sql=case["broken_sql"])

    start = time.perf_counter()
    try:
        final = graph.invoke(state)
        status = classify(final, gold_rows)
    except Exception as exc:  # noqa: BLE001 - one bad case must not stop the run
        final = {"validation_error": f"{type(exc).__name__}: {exc}"}
        status = "system_error"
    seconds = time.perf_counter() - start

    return {
        "question": case["question"],
        "fault": case["fault"],
        "status": status,
        "attempts": final.get("retry_count", 0),
        "model": settings.LLM_MODEL,
        "date": str(date.today()),
        "latency_s": round(seconds, 2),
        "broken_sql": case["broken_sql"],
        "final_sql": final.get("generated_sql", ""),
        "error": final.get("llm_error")
        or final.get("database_error")
        or final.get("validation_error")
        or "",
    }


def run(n: int = 20, graph=None) -> pd.DataFrame:
    """Run up to n injected-fault cases. `graph` is for tests; by default the real one."""
    questions = json.loads(QUESTIONS_PATH.read_text(encoding="utf-8"))
    cases = select_cases(build_cases(questions, run_query), n)
    graph = graph or build_graph(start="validate")
    schema = get_schema_text()

    records = []
    for i, case in enumerate(cases, 1):
        record = _solve(case, graph, schema)
        records.append(record)
        print(f"[{i:>2}/{len(cases)}] {record['status']:<12} {case['fault']:<16} "
              f"{case['question']}")
    return pd.DataFrame(records)


# -------------------------------------------------------------------- reporting
def _by_fault(scored: pd.DataFrame) -> list[str]:
    lines = ["| fault | cases | recovered | mean attempts used |", "|---|---|---|---|"]
    for name, g in scored.groupby("fault", sort=False):
        recovered = int((g["status"] == "correct").sum())
        lines.append(f"| {name} | {len(g)} | {recovered}/{len(g)} | {g['attempts'].mean():.1f} |")
    return lines


def _count(df: pd.DataFrame, status: str) -> int:
    return int((df["status"] == status).sum())


def report(df: pd.DataFrame) -> str:
    model = df["model"].iloc[0] if len(df) else settings.LLM_MODEL
    day = df["date"].iloc[0] if len(df) else date.today()
    lines = [
        "# Repair benchmark results",
        "",
        f"Model `{model}` · {day} · {len(df)} injected faults "
        f"· max {settings.MAX_SQL_REPAIR_RETRIES} repair attempts",
        "",
        "Each case is a correct query with one realistic mistake injected, checked to fail on "
        "the database. The agent starts at validation with the broken query, so without the "
        "repair loop every case would fail. The faults are synthetic: this measures how well "
        "the model fixes a given error, not how often it makes one.",
        "",
    ]

    scored = df[~df["status"].isin(NOT_SCORED)]
    if scored.empty:
        lines.append(
            "**No case could be scored**: the LLM or the system failed every time. "
            "Check OPENROUTER_API_KEY and LLM_MODEL in `.env`, then run again."
        )
    else:
        recovered = scored[scored["status"] == "correct"]
        low, high = wilson_interval(len(recovered), len(scored))
        lines += [
            "| Metric | Value |",
            "|---|---|",
            f"| Recovered with the correct result | **{fraction(len(recovered), len(scored))}**, "
            f"95% CI {low:.0%}-{high:.0%} |",
            f"| Ran, but returned different rows | {_count(scored, 'wrong_result')} |",
            f"| Still failing after the last attempt | {_count(scored, 'sql_error')} |",
            f"| Not scored (LLM or system error) | {len(df) - len(scored)} |",
        ]
        if len(recovered):
            lines.append(
                f"| Attempts used by recovered cases (mean) | {recovered['attempts'].mean():.1f} |"
            )
        lines += ["", *_by_fault(scored)]

    failures = df[df["status"] != "correct"]
    if len(failures):
        lines += ["", "## Cases not recovered", "",
                  "| Question | Fault | Status | Final SQL | Last error |", "|---|---|---|---|---|"]
        for _, r in failures.iterrows():
            sql = r["final_sql"].replace("\n", " ").replace("|", "\\|")
            err = r["error"].replace("\n", " ").replace("|", "\\|")
            lines.append(f"| {r['question']} | {r['fault']} | {r['status']} | `{sql[:100]}` "
                         f"| {err[:100]} |")
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--n", type=int, default=20, help="number of injected faults (default 20)")
    args = parser.parse_args()

    print(f"Running up to {args.n} cases: at least {args.n} LLM requests, at most "
          f"{args.n * settings.MAX_SQL_REPAIR_RETRIES}.")
    df = run(args.n)
    df.to_csv(CSV_PATH, index=False)
    text = report(df)
    REPORT_PATH.write_text(text, encoding="utf-8", newline="\n")
    print("\n" + text)
    print(f"Wrote {CSV_PATH.name} and {REPORT_PATH.name}")


if __name__ == "__main__":
    main()
