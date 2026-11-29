"""Realistic mistakes to inject into a correct SQL query, for the repair benchmark.

Each fault is a function `sql -> broken sql`, or None when it does not apply to that query.
They copy errors a language model really makes against this schema: a column name it
guessed (`year` for `release_year`, `id` for `movie_id`), a singular table name, a missing
GROUP BY, and a trailing comma before FROM. Text inside quotes is never touched.
"""
from __future__ import annotations

import re
from collections.abc import Callable

# (real name, the name a model tends to guess). The first one that appears is replaced.
_COLUMN_GUESSES = [
    ("release_year", "year"), ("runtime", "duration"), ("language", "lang"),
    ("rating", "score"), ("title", "name"),
    ("movie_id", "id"), ("director_id", "id"), ("genre_id", "id"), ("actor_id", "id"),
]
_TABLE_GUESSES = [
    ("movies", "movie"), ("directors", "director"), ("actors", "actor"),
    ("genres", "genre"), ("ratings", "rating"),
]

_LITERAL = re.compile(r"('(?:[^']|'')*')")
_GROUP_BY = re.compile(
    r"\s+GROUP\s+BY\s+.+?(?=\s+(?:HAVING|ORDER\s+BY|LIMIT)\b|\s*[;)]|\s*$)",
    re.IGNORECASE | re.DOTALL,
)
_FROM = re.compile(r"\s+FROM\b", re.IGNORECASE)


def _rename(sql: str, guesses: list[tuple[str, str]]) -> str | None:
    """Replace the first listed identifier found (whole word, outside quotes) by its guess."""
    parts = _LITERAL.split(sql)  # odd positions are the quoted literals
    for real, guess in guesses:
        word = re.compile(rf"\b{real}\b", re.IGNORECASE)
        if any(word.search(part) for part in parts[::2]):
            return "".join(
                part if i % 2 else word.sub(guess, part) for i, part in enumerate(parts)
            )
    return None


def wrong_column(sql: str) -> str | None:
    return _rename(sql, _COLUMN_GUESSES)


def wrong_table(sql: str) -> str | None:
    return _rename(sql, _TABLE_GUESSES)


def missing_group_by(sql: str) -> str | None:
    broken, count = _GROUP_BY.subn("", sql, count=1)
    return broken if count else None


def syntax_error(sql: str) -> str | None:
    broken, count = _FROM.subn(", FROM", sql, count=1)
    return broken if count else None


FAULTS: dict[str, Callable[[str], str | None]] = {
    "wrong_column": wrong_column,
    "wrong_table": wrong_table,
    "missing_group_by": missing_group_by,
    "syntax_error": syntax_error,
}


def candidate_faults(sql: str) -> dict[str, str]:
    """Every fault that applies to `sql`, as {fault name: broken query}."""
    broken = {name: fn(sql) for name, fn in FAULTS.items()}
    return {name: b for name, b in broken.items() if b}
