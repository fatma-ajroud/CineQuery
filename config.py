"""Environment-driven settings, loaded from `.env`.

    from config import settings
"""
from __future__ import annotations

import os

from dotenv import load_dotenv

load_dotenv()  # reads .env from the repo root if present


def _database_url() -> str:
    """DATABASE_URL if set, otherwise built from the same POSTGRES_* values
    that docker-compose uses, so the app and the container cannot disagree."""
    if url := os.getenv("DATABASE_URL"):
        return url
    user = os.getenv("POSTGRES_USER", "movies")
    password = os.getenv("POSTGRES_PASSWORD", "movies")
    host = os.getenv("POSTGRES_HOST", "localhost")
    port = os.getenv("POSTGRES_PORT", "5432")
    db = os.getenv("POSTGRES_DB", "moviesdb")
    return f"postgresql+psycopg2://{user}:{password}@{host}:{port}/{db}"


class Settings:
    # LLM (OpenRouter, OpenAI-compatible API)
    OPENROUTER_API_KEY: str = os.getenv("OPENROUTER_API_KEY", "")
    OPENROUTER_BASE_URL: str = os.getenv("OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1")
    LLM_MODEL: str = os.getenv("LLM_MODEL", "nvidia/nemotron-3-super-120b-a12b:free")
    OPENROUTER_APP_NAME: str = os.getenv("OPENROUTER_APP_NAME", "CineQuery")
    OPENROUTER_SITE_URL: str = os.getenv("OPENROUTER_SITE_URL", "http://localhost:8501")

    # Database
    DATABASE_URL: str = _database_url()
    # Cancel any query running longer than this (guards against runaway LLM SQL).
    QUERY_TIMEOUT_MS: int = int(os.getenv("QUERY_TIMEOUT_MS", "10000"))

    # Agent
    MAX_SQL_REPAIR_RETRIES: int = int(os.getenv("MAX_SQL_REPAIR_RETRIES", "3"))


settings = Settings()
