"""Application settings, loaded once from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import lru_cache


def _env_list(name: str, default: str) -> list[str]:
    return [item.strip() for item in os.getenv(name, default).split(",") if item.strip()]


@dataclass(frozen=True)
class Settings:
    llm_base_url: str = field(default_factory=lambda: os.getenv("LLM_BASE_URL", "https://openrouter.ai/api/v1"))
    llm_api_key: str = field(default_factory=lambda: os.getenv("LLM_API_KEY", ""))
    # One or more models; with OpenRouter the extra ones act as automatic fallbacks.
    llm_models: list[str] = field(
        default_factory=lambda: _env_list(
            "LLM_MODELS",
            "nvidia/nemotron-3-ultra-550b-a55b:free,google/gemma-4-26b-a4b-it:free,nvidia/nemotron-3.5-super-vl:free",
        )
    )
    # Paid fallback, used only when the free models are unavailable (quota used up, rate limited, errors).
    llm_paid_models: list[str] = field(
        default_factory=lambda: _env_list(
            "LLM_PAID_MODELS", "deepseek/deepseek-v4.1-flash,google/gemini-2.5-flash-lite"
        )
    )
    # Includes hidden reasoning tokens of "thinking" models, so keep it well above the visible answer length.
    llm_max_tokens: int = field(default_factory=lambda: int(os.getenv("LLM_MAX_TOKENS", "4000")))
    llm_timeout_s: float = field(default_factory=lambda: float(os.getenv("LLM_TIMEOUT_S", "120")))

    # Hard limit for user questions: longer ones are rejected by the API (not truncated).
    max_message_chars: int = field(default_factory=lambda: int(os.getenv("MAX_MESSAGE_CHARS", "1000")))
    # Earlier assistant answers sent back as context are trimmed to this length.
    max_context_answer_chars: int = field(default_factory=lambda: int(os.getenv("MAX_CONTEXT_ANSWER_CHARS", "4000")))
    max_history_turns: int = field(default_factory=lambda: int(os.getenv("MAX_HISTORY_TURNS", "8")))
    rate_limit_per_minute: int = field(default_factory=lambda: int(os.getenv("RATE_LIMIT_PER_MINUTE", "6")))
    # Fair use: model-answered questions per visitor (IP) in any 24 hours. Cached/local answers don't count.
    fair_use_per_day: int = field(default_factory=lambda: int(os.getenv("FAIR_USE_PER_DAY", "20")))
    # Reuse a stored answer for an identical first question asked within this many days (0 = off).
    answer_cache_days: int = field(default_factory=lambda: int(os.getenv("ANSWER_CACHE_DAYS", "7")))

    site_url: str = field(default_factory=lambda: os.getenv("SITE_URL", "http://localhost:8000"))

    # Conversation log (SQLite) shared by the chat site and the admin dashboard.
    db_path: str = field(default_factory=lambda: os.getenv("DB_PATH", "data/chat.db"))
    ip_hash_salt: str = field(default_factory=lambda: os.getenv("IP_HASH_SALT", ""))
    admin_user: str = field(default_factory=lambda: os.getenv("ADMIN_USER", "admin"))
    admin_password: str = field(default_factory=lambda: os.getenv("ADMIN_PASSWORD", ""))


@lru_cache
def get_settings() -> Settings:
    return Settings()
