"""Streamlit UI for CineQuery.

Run from the repo root:  streamlit run app/streamlit_app.py

An empty page shows the search box and example questions. Each answer is a sentence,
the SQL that produced it (in an expander) and the result rows as a table.
Questions that are not about movies get a short note instead (no SQL, no table).
The look lives in app/style.css and .streamlit/config.toml.
"""
import html
import sys
from pathlib import Path

import pandas as pd
import streamlit as st

# Streamlit runs this file as a script, so add the project root for the imports below.
sys.path.append(str(Path(__file__).resolve().parent.parent))

from agent.graph import credentials_configured, run_agent  # noqa: E402

st.set_page_config(page_title="CineQuery", page_icon="🎬", layout="centered")
st.markdown(
    "<style>" + (Path(__file__).parent / "style.css").read_text(encoding="utf-8") + "</style>",
    unsafe_allow_html=True,
)

EXAMPLE_QUESTIONS = [
    "How many movies are in the database?",
    "Who are the highest-rated directors?",
    "Which actors appeared in Inception?",
    "Which genres have an average rating above 8?",
]

if "history" not in st.session_state:
    st.session_state.history = []  # list of dicts: question/sql/columns/rows/answer/error/refused


def render_turn(index: int, turn: dict) -> None:
    st.markdown(
        f'<div class="qrow"><span class="q">{html.escape(turn["question"])}</span></div>',
        unsafe_allow_html=True,
    )
    with st.container(key=f"turn-{index}"):
        if turn.get("error"):
            after = f" after {turn['repairs']} repair attempt(s)" if turn["repairs"] else ""
            st.error(f"Could not answer{after}: {turn['error']}")
            return

        if turn.get("refused"):
            # Not a failure: the question was outside the movie database. No SQL, no table.
            st.markdown(
                f'<div class="refusal">{html.escape(turn["answer"])}</div>',
                unsafe_allow_html=True,
            )
            return

        st.markdown(turn["answer"])

        label = "Generated SQL" + (f" (repaired {turn['repairs']}x)" if turn["repairs"] else "")
        with st.expander(label, expanded=False):
            st.code(turn["sql"], language="sql")

        if turn["rows"]:
            df = pd.DataFrame(turn["rows"], columns=turn["columns"])
            st.dataframe(df, width="stretch", hide_index=True)


def ask(question: str) -> None:
    with st.spinner("Writing and checking the SQL..."):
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
            "refused": result.get("refused", False),
        }
    )


def show_hero() -> str | None:
    """The empty-state page: title and example questions. Returns a clicked example."""
    st.markdown(
        '<div class="hero">'
        '<p class="eyebrow">CineQuery</p>'
        "<h1>Ask anything about<br><span>your movie database</span></h1>"
        '<p class="sub">Ask in plain English. The agent writes the SQL, checks it '
        "and runs it read-only.</p>"
        "</div>",
        unsafe_allow_html=True,
    )
    picked = None
    columns = st.columns(2)
    for i, example in enumerate(EXAMPLE_QUESTIONS):
        if columns[i % 2].button(example, key=f"example-{i}", width="stretch"):
            picked = example
    return picked


def show_header() -> None:
    left, right = st.columns([4, 1], vertical_alignment="center")
    left.markdown('<p class="wordmark">CINEQUERY</p>', unsafe_allow_html=True)
    if right.button("New chat", key="clear"):
        st.session_state.history = []
        st.rerun()


# --- Page ----------------------------------------------------------------------
typed = st.chat_input("Ask about movies, directors, actors, ratings...")
picked = None

if not credentials_configured():
    st.warning(
        "No OPENROUTER_API_KEY found. Copy .env.example to .env and add your key (see README).",
        icon="⚠️",
    )

if st.session_state.history:
    show_header()
    for i, turn in enumerate(st.session_state.history):
        render_turn(i, turn)
else:
    picked = show_hero()

if question := typed or picked:
    ask(question)
    st.rerun()
