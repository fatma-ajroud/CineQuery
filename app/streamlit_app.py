"""Streamlit chat UI for CineQuery.

Run with:  streamlit run app/streamlit_app.py

Each question is answered with a sentence, the SQL that produced it (in an
expander) and the result rows as a table.
"""
import sys
from pathlib import Path

import pandas as pd
import streamlit as st

# Streamlit runs this file as a script, so add the project root for the imports below.
sys.path.append(str(Path(__file__).resolve().parent.parent))

from agent.graph import credentials_configured, run_agent  # noqa: E402

st.set_page_config(
    page_title="CineQuery",
    page_icon="🎬",
    layout="centered",
)

EXAMPLE_QUESTIONS = [
    "How many movies are in the database?",
    "Which directors have the highest average movie rating?",
    "Which actors appeared in Inception?",
    "Which genres have an average rating above 8?",
]

if "history" not in st.session_state:
    st.session_state.history = []  # list of dicts: question/sql/columns/rows/answer/error


def render_turn(turn: dict) -> None:
    with st.chat_message("user"):
        st.markdown(turn["question"])

    with st.chat_message("assistant"):
        if turn.get("error"):
            st.error(f"Could not answer after {turn['repairs']} repair attempt(s): {turn['error']}")
            return

        st.markdown(turn["answer"])

        label = "Generated SQL" + (f" (repaired {turn['repairs']}x)" if turn["repairs"] else "")
        with st.expander(label, expanded=False):
            st.code(turn["sql"], language="sql")

        if turn["rows"]:
            df = pd.DataFrame(turn["rows"], columns=turn["columns"])
            st.dataframe(df, width="stretch", hide_index=True)


def ask(question: str) -> None:
    with st.spinner("Thinking through the schema and generating SQL..."):
        result = run_agent(question)

    st.session_state.history.append(
        {
            "question": question,
            "sql": result["sql"],
            "columns": result["columns"],
            "rows": result["rows"],
            "answer": result["answer"],
            "repairs": result["repairs"],
            "error": result["error"],
        }
    )


# --- Sidebar -----------------------------------------------------------
with st.sidebar:
    st.header("🎬 CineQuery")
    st.caption(
        "Ask questions in plain English. The agent generates SQL, "
        "runs it against PostgreSQL, and explains the result."
    )

    st.subheader("Try an example")
    for example in EXAMPLE_QUESTIONS:
        if st.button(example, width="stretch", key=f"ex_{example}"):
            ask(example)

    st.divider()
    if st.button("Clear conversation", width="stretch"):
        st.session_state.history = []
        st.rerun()

    st.divider()
    if credentials_configured():
        st.success("OpenRouter key and database URL are set", icon="✅")
    else:
        st.warning(
            "No OPENROUTER_API_KEY found. Copy .env.example to .env and add your key "
            "(see README).",
            icon="⚠️",
        )

# --- Main chat area ------------------------------------------------------
st.title("Ask your movie database anything")

for turn in st.session_state.history:
    render_turn(turn)

question = st.chat_input("e.g. Which director has directed more than three movies?")
if question:
    ask(question)
    st.rerun()
