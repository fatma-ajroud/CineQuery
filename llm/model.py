"""OpenRouter LLM client.

OpenRouter exposes an OpenAI-compatible API, so `ChatOpenAI` from
langchain-openai is pointed at its base URL.
"""
from __future__ import annotations

from langchain_openai import ChatOpenAI

from config import settings


def get_llm(temperature: float = 0.0, model: str | None = None) -> ChatOpenAI:
    """Return a configured chat model.

    Temperature defaults to 0 for deterministic SQL generation. Pass `model`
    to override `LLM_MODEL`, e.g. to compare models on the same prompts.
    """
    return ChatOpenAI(
        model=model or settings.LLM_MODEL,
        temperature=temperature,
        api_key=settings.OPENROUTER_API_KEY,
        base_url=settings.OPENROUTER_BASE_URL,
        # OpenRouter uses these headers for attribution / rankings.
        default_headers={
            "HTTP-Referer": settings.OPENROUTER_SITE_URL,
            "X-Title": settings.OPENROUTER_APP_NAME,
        },
    )
