"""Тесты не зависят от личного .env разработчика.

Без этого тест «нет ключа → код выхода 3» при настоящем ключе в .env уходил в реальный API:
main() перечитывал .env, запускал полный прогон и тратил квоту.
"""

import pytest

_ENV = (
    "LLM_PROVIDER", "LLM_MODEL", "LLM_CONCURRENCY", "LLM_TIMEOUT", "LLM_MAX_RETRIES", "LLM_MIN_INTERVAL",
    "GEMINI_API_KEY", "GEMINI_MODEL", "GEMINI_BASE_URL", "GEMINI_THINKING_LEVEL",
    "OPENAI_API_KEY", "OPENAI_MODEL", "OPENAI_BASE_URL",
    "ANTHROPIC_API_KEY", "ANTHROPIC_MODEL", "ANTHROPIC_BASE_URL",
    "OLLAMA_BASE_URL", "OLLAMA_MODEL",
    "REQCHECK_LOCAL_ENGINE", "REQCHECK_MODE", "REQCHECK_BATCH_SIZE", "REQCHECK_CACHE",
    "TELEGRAM_BOT_TOKEN", "TELEGRAM_ALLOWED_CHATS",
)


@pytest.fixture(autouse=True)
def _isolated_env(monkeypatch):
    for name in _ENV:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr("reqcheck.cli.load_env", lambda *a, **k: None)
    monkeypatch.setattr("reqcheck.bot.load_env", lambda *a, **k: None)
