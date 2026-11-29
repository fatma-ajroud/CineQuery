"""LangGraph workflow for the Text-to-SQL agent.

    analyze -> schema -> generate_sql
        generate_sql -- out of scope --> interpret (refusal, nothing is run)
        generate_sql -- otherwise -->    validate
        validate  -- valid -->    execute
        validate  -- invalid -->  repair (retries left) or interpret (give up)
        execute   -- success -->  interpret
        execute   -- error -->    repair (retries left) or interpret (give up)
        repair    -------------->  validate
        interpret -------------->  END
"""
from __future__ import annotations

from langgraph.graph import END, START, StateGraph

from agent.nodes.analyze import analyze_node
from agent.nodes.execute import execute_node
from agent.nodes.generate_sql import generate_sql_node
from agent.nodes.interpret import interpret_node
from agent.nodes.repair import repair_node
from agent.nodes.schema import schema_node
from agent.nodes.validate import validate_node
from agent.state import AgentState, new_state
from config import settings


def _retries_left(state: AgentState) -> bool:
    return state.get("retry_count", 0) < settings.MAX_SQL_REPAIR_RETRIES


def _after_generate(state: AgentState) -> str:
    return "interpret" if state.get("out_of_scope") else "validate"


def _after_validate(state: AgentState) -> str:
    if state.get("validation_result"):
        return "execute"
    return "repair" if _retries_left(state) else "interpret"


def _after_execute(state: AgentState) -> str:
    if state.get("database_error") is None:
        return "interpret"
    return "repair" if _retries_left(state) else "interpret"


def build_graph(start: str = "analyze"):
    """Compile the workflow.

    `start` is the first node to run. The default runs everything; the repair benchmark
    starts at "validate" with a query that is already written (and broken).
    """
    g = StateGraph(AgentState)

    g.add_node("analyze", analyze_node)
    g.add_node("schema", schema_node)
    g.add_node("generate_sql", generate_sql_node)
    g.add_node("validate", validate_node)
    g.add_node("execute", execute_node)
    g.add_node("repair", repair_node)
    g.add_node("interpret", interpret_node)

    g.add_edge(START, start)
    g.add_edge("analyze", "schema")
    g.add_edge("schema", "generate_sql")
    g.add_conditional_edges(
        "generate_sql", _after_generate, {"validate": "validate", "interpret": "interpret"}
    )
    g.add_conditional_edges(
        "validate",
        _after_validate,
        {"execute": "execute", "repair": "repair", "interpret": "interpret"},
    )
    g.add_conditional_edges(
        "execute", _after_execute, {"interpret": "interpret", "repair": "repair"}
    )
    g.add_edge("repair", "validate")
    g.add_edge("interpret", END)

    return g.compile()


graph_app = build_graph()


def answer_question(question: str, *, summarize: bool = True) -> AgentState:
    """Run the full workflow on one question and return the final state.

    `summarize=False` skips the final LLM call that phrases the answer; the
    evaluation uses it because only the SQL and its result are scored.
    """
    return graph_app.invoke(new_state(question, summarize=summarize))


def credentials_configured() -> bool:
    """True if an API key and a database URL are set (does not check they work)."""
    return bool(settings.OPENROUTER_API_KEY) and bool(settings.DATABASE_URL)


def run_agent(question: str) -> dict:
    """Run one question and return a flat dict for the UI. Never raises."""
    try:
        state = answer_question(question)
    except Exception as exc:  # noqa: BLE001 - shown in the UI instead of crashing it
        return {"sql": "", "columns": [], "rows": [], "answer": "", "repairs": 0,
                "error": str(exc), "refused": False}

    rows = state.get("query_result") or []
    error = None
    if state.get("query_result") is None:
        error = (
            state.get("llm_error")
            or state.get("database_error")
            or state.get("validation_error")
        )
    return {
        "sql": state.get("generated_sql", ""),
        "columns": list(rows[0].keys()) if rows else [],
        "rows": rows,
        "answer": state.get("final_answer", ""),
        "repairs": state.get("retry_count", 0),
        "error": error,
        "refused": bool(state.get("out_of_scope")),
    }


if __name__ == "__main__":  # python -m agent.graph "your question"
    import sys

    result = answer_question(" ".join(sys.argv[1:]) or "How many movies are in the database?")
    print("SQL:   ", result.get("generated_sql"))
    print("Rows:  ", result.get("query_result"))
    print("Answer:", result.get("final_answer"))
