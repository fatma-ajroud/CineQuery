"""Node 3 - SQL generation: ask the LLM for a first attempt at the query."""
from __future__ import annotations

from agent.state import AgentState
from llm.sql_generator import generate_sql


def generate_sql_node(state: AgentState) -> AgentState:
    try:
        sql = generate_sql(question=state["question"], schema=state["schema"])
    except Exception as exc:  # noqa: BLE001 - an LLM outage goes through the retry loop
        return {
            "generated_sql": "",
            "llm_error": str(exc),
            "validation_error": None,
            "database_error": None,
        }
    return {
        "generated_sql": sql,
        "llm_error": None,
        "validation_error": None,
        "database_error": None,
    }
