"""Node 1 - Question analysis.

Currently only trims whitespace. It is the place to add intent detection, for
example refusing questions that are not about movies.
"""
from __future__ import annotations

from agent.state import AgentState


def analyze_node(state: AgentState) -> AgentState:
    return {"question": state["question"].strip()}
