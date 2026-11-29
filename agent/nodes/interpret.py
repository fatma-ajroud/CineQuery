"""Node 7 - Interpretation.

Turns the result rows into a short natural-language answer, or explains why no
answer could be produced. A refused question gets a fixed message (no LLM call).
"""
from __future__ import annotations

from agent.state import AgentState
from llm.sql_generator import format_answer

OUT_OF_SCOPE_MESSAGE = (
    "I can only answer questions about the movie database: movies, directors, actors, "
    "genres and ratings. Try rephrasing your question."
)


def interpret_node(state: AgentState) -> AgentState:
    if state.get("out_of_scope"):
        return {"final_answer": OUT_OF_SCOPE_MESSAGE}

    rows = state.get("query_result")

    if rows is None:
        if state.get("llm_error"):
            reason = f"the language model could not be reached ({state['llm_error']})"
        else:
            error = state.get("database_error") or state.get("validation_error")
            reason = (
                f"no valid query after {state.get('retry_count', 0)} repair attempt(s) "
                f"(last error: {error})"
            )
        return {"final_answer": f"Sorry, I couldn't answer that: {reason}."}

    if not state.get("summarize", True):
        return {"final_answer": ""}

    try:
        answer = format_answer(state["question"], rows)
    except Exception as exc:  # noqa: BLE001 - the query worked; don't lose the rows
        answer = f"The query returned {len(rows)} row(s), but summarizing them failed: {exc}"
    return {"final_answer": answer}
