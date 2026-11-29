"""Node 1 - Question analysis.

Placeholder: it only trims whitespace. Refusing questions the database cannot answer
is done by the SQL generation step (see `generate_sql.py`), which costs no extra LLM call.
"""
from __future__ import annotations

from agent.state import AgentState


def analyze_node(state: AgentState) -> AgentState:
    return {"question": state["question"].strip()}
