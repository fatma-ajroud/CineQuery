"""Node 6 - Repair.

Sends the question, the failing SQL and its error back to the LLM for a
corrected query, and counts the attempt. The graph enforces the retry limit.
"""
from __future__ import annotations

from agent.state import AgentState
from llm.sql_generator import repair_sql


def repair_node(state: AgentState) -> AgentState:
    retry_count = state.get("retry_count", 0) + 1
    error = state.get("database_error") or state.get("validation_error") or "unknown error"
    try:
        fixed = repair_sql(
            question=state["question"],
            schema=state["schema"],
            generated_sql=state.get("generated_sql", ""),
            error=error,
        )
    except Exception as exc:  # noqa: BLE001 - a failed LLM call still uses up a retry
        return {
            "generated_sql": "",
            "retry_count": retry_count,
            "llm_error": str(exc),
            "validation_error": None,
            "database_error": None,
        }
    return {
        "generated_sql": fixed,
        "retry_count": retry_count,
        "llm_error": None,
        "validation_error": None,
        "database_error": None,
    }
