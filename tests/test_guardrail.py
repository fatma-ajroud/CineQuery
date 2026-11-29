"""The out-of-scope guardrail: how a refusal is recognised, and that the prompt asks for it."""
import pytest

from llm.prompts import FEW_SHOT_EXAMPLES, OUT_OF_SCOPE, SQL_GENERATION_PROMPT, SQL_SYSTEM_PROMPT
from llm.sql_generator import is_out_of_scope


@pytest.mark.parametrize(
    "reply",
    ["OUT_OF_SCOPE", "out_of_scope", "Out of scope.", "OUT-OF-SCOPE", "  OUT_OF_SCOPE\n",
     "OUT_OF_SCOPE: this is about the weather"],
)
def test_refusals_are_recognised(reply):
    assert is_out_of_scope(reply)


@pytest.mark.parametrize(
    "reply",
    ["SELECT COUNT(*) FROM movies", "SELECT 'out of scope' AS note", "", "I cannot do that"],
)
def test_sql_is_not_mistaken_for_a_refusal(reply):
    assert not is_out_of_scope(reply)


def test_the_prompts_use_the_token_the_code_looks_for():
    assert OUT_OF_SCOPE in SQL_SYSTEM_PROMPT
    assert OUT_OF_SCOPE in SQL_GENERATION_PROMPT
    assert f"SQL: {OUT_OF_SCOPE}" in FEW_SHOT_EXAMPLES
