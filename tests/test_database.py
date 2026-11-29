"""Checks against the real PostgreSQL database. Skipped when it is not running
(start it with `docker compose up -d db`)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from sqlalchemy.exc import DBAPIError

import db
from config import settings


@pytest.fixture(scope="module", autouse=True)
def database():
    try:
        with db.get_engine().connect():
            pass
    except Exception:
        pytest.skip("PostgreSQL is not reachable")


def test_seed_data_is_loaded():
    assert db.run_query("SELECT COUNT(*) AS n FROM movies") == [{"n": 50}]


def test_queries_run_in_a_read_only_transaction():
    with pytest.raises(DBAPIError, match="read-only"):
        db.run_query("SELECT nextval('movies_movie_id_seq')")


def test_slow_queries_are_cancelled(monkeypatch):
    monkeypatch.setattr(settings, "QUERY_TIMEOUT_MS", 200)
    monkeypatch.setattr(db, "_engine", None)  # force a new engine with the short timeout
    try:
        with pytest.raises(DBAPIError, match="statement timeout"):
            db.run_query("SELECT pg_sleep(5)")
    finally:
        db._engine = None  # do not leak the short-timeout engine into other tests


def test_every_gold_query_runs_and_returns_rows():
    questions = json.loads(
        (Path(__file__).resolve().parent.parent / "evaluation" / "questions.json")
        .read_text(encoding="utf-8")
    )
    assert len(questions) == 38
    for item in questions:
        assert db.run_query(item["expected_sql"]), item["question"]
