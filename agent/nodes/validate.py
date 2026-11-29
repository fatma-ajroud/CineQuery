"""Node 4 - SQL validation, before anything touches the database.

Checks, in order: not empty; exactly one statement; it is a SELECT; no
data-changing keyword; at least one real table is referenced.

This is a first filter, not the safety guarantee: the database connection is
read-only and has a statement timeout (see db.py).
"""
from __future__ import annotations

import sqlparse
from sqlalchemy import inspect

from agent.state import AgentState
from db import get_engine

# Data- or schema-changing statements that must not appear in generated SQL.
_FORBIDDEN = {
    "INSERT", "UPDATE", "DELETE", "DROP", "ALTER", "TRUNCATE",
    "CREATE", "GRANT", "REVOKE", "MERGE", "CALL", "COPY",
}


def _known_tables() -> set[str]:
    return set(inspect(get_engine()).get_table_names(schema="public"))


def _reject(message: str) -> AgentState:
    return {"validation_result": False, "validation_error": message}


def validate_node(state: AgentState) -> AgentState:
    sql = state.get("generated_sql", "").strip()
    if not sql:
        return _reject("Empty SQL query.")

    statements = [s for s in sqlparse.parse(sql) if str(s).strip()]
    if len(statements) != 1:
        return _reject("Expected exactly one SQL statement.")

    stmt = statements[0]
    if stmt.get_type() != "SELECT":
        return _reject("Only SELECT queries are allowed.")

    tokens = {t.value.upper() for t in stmt.flatten()}
    if hit := _FORBIDDEN & tokens:
        return _reject(f"Forbidden keyword(s): {', '.join(sorted(hit))}.")

    # Best effort: a flat token scan cannot tell tables from columns or aliases, so
    # only reject queries that mention no real table at all (a hallucinated schema).
    try:
        known = {t.lower() for t in _known_tables()}
    except Exception:  # noqa: BLE001 - database unreachable: skip this check
        known = set()
    if known and not ({t.value.lower().strip('"') for t in stmt.flatten()} & known):
        return _reject("Query references no known table.")

    return {"validation_result": True, "validation_error": None}
