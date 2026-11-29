"""Node 3 - SQL generation: ask the LLM for a first attempt at the query.

If the question is outside what the database can answer, the model replies OUT_OF_SCOPE
and the graph skips straight to `interpret`.
"""
from __future__ import annotations

from agent.state import AgentState
from llm.sql_generator import generate_sql, is_out_of_scope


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
    if is_out_of_scope(sql):
        return {
            "generated_sql": "",
            "out_of_scope": True,
            "llm_error": None,
            "validation_error": None,
            "database_error": None,
        }
    return {
        "generated_sql": sql,
        "llm_error": None,
        "validation_error": None,
        "database_error": None,
    }
