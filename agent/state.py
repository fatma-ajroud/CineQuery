"""Shared state passed between the LangGraph nodes.

Each node reads some keys and returns the keys it changes.
"""
from __future__ import annotations

from typing import Any, TypedDict


class AgentState(TypedDict, total=False):
    question: str  # the user's question
    summarize: bool  # False skips the final LLM answer (used by the evaluation)
    schema: str  # live database schema, as text
    generated_sql: str  # latest SQL from the LLM
    validation_result: bool  # True if the SQL passed validation
    validation_error: str | None  # why validation failed
    query_result: list[dict[str, Any]] | None  # rows returned by PostgreSQL
    database_error: str | None  # error returned by PostgreSQL
    llm_error: str | None  # set when the LLM call itself failed (key, quota, network)
    out_of_scope: bool  # True if the model refused: the database cannot answer the question
    retry_count: int  # repair attempts so far
    final_answer: str  # natural-language answer for the user


def new_state(question: str, *, summarize: bool = True) -> AgentState:
    """Fresh state for one run."""
    return AgentState(
        question=question,
        summarize=summarize,
        schema="",
        generated_sql="",
        validation_result=False,
        validation_error=None,
        query_result=None,
        database_error=None,
        llm_error=None,
        out_of_scope=False,
        retry_count=0,
        final_answer="",
    )
