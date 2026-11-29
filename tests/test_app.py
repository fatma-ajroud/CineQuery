"""The Streamlit page renders and reacts to a question (fake agent, no LLM or database)."""
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

import agent.graph as graph

APP = str(Path(__file__).resolve().parent.parent / "app" / "streamlit_app.py")

ANSWER = {
    "sql": "SELECT 1", "columns": ["n"], "rows": [{"n": 1}],
    "answer": "There is one.", "repairs": 0, "error": None,
}


@pytest.fixture
def page(monkeypatch):
    monkeypatch.setattr(graph, "credentials_configured", lambda: True)
    monkeypatch.setattr(graph, "run_agent", lambda question: dict(ANSWER))
    return AppTest.from_file(APP, default_timeout=30)


def test_empty_page_shows_examples_and_no_setup_status(page):
    at = page.run()
    assert not at.exception
    assert len(at.button) == 4  # the four example questions
    assert not at.success       # no "key and database are set" banner
    assert not at.warning


def test_missing_key_shows_a_warning(page, monkeypatch):
    monkeypatch.setattr(graph, "credentials_configured", lambda: False)
    at = page.run()
    assert "OPENROUTER_API_KEY" in at.warning[0].value


def test_clicking_an_example_shows_the_answer(page):
    at = page.run()
    at.button(key="example-0").click().run()
    assert not at.exception
    assert any("There is one." in m.value for m in at.markdown)
    assert at.expander[0].label == "Generated SQL"
    assert [b.key for b in at.button] == ["clear"]  # examples are replaced by "New chat"


def test_new_chat_clears_the_conversation(page):
    at = page.run()
    at.button(key="example-0").click().run()
    at.button(key="clear").click().run()
    assert len(at.button) == 4


def test_failed_question_shows_the_error(page, monkeypatch):
    failed = {**ANSWER, "rows": [], "answer": "", "error": "rate limit"}
    monkeypatch.setattr(graph, "run_agent", lambda question: dict(failed))
    at = page.run()
    at.button(key="example-0").click().run()
    assert at.error[0].value == "Could not answer: rate limit"
