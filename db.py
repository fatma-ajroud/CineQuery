"""Database access: SQLAlchemy engine, schema introspection, read-only query execution."""
from __future__ import annotations

from typing import Any

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import Engine

from config import settings

_engine: Engine | None = None


def get_engine() -> Engine:
    """Create the engine once and reuse it."""
    global _engine
    if _engine is None:
        _engine = create_engine(
            settings.DATABASE_URL,
            pool_pre_ping=True,
            connect_args={"options": f"-c statement_timeout={settings.QUERY_TIMEOUT_MS}"},
        )
    return _engine


def get_schema_text() -> str:
    """Compact `table(column type, ...)` description of the live schema, for prompts."""
    inspector = inspect(get_engine())
    lines: list[str] = []
    for table in inspector.get_table_names(schema="public"):
        cols = inspector.get_columns(table, schema="public")
        col_desc = ", ".join(f"{c['name']} {c['type']}" for c in cols)
        lines.append(f"{table}({col_desc})")
    return "\n".join(lines)


def run_query(sql: str) -> list[dict[str, Any]]:
    """Run `sql` in a read-only transaction and return the rows as dicts.

    Read-only is enforced by PostgreSQL itself, so it holds even if the SQL
    validator misses something (e.g. `SELECT nextval(...)` or `SELECT ... INTO`).
    """
    with get_engine().connect().execution_options(postgresql_readonly=True) as conn:
        result = conn.execute(text(sql))
        return [dict(row) for row in result.mappings().all()]
