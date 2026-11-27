"""Настройки агента. Всё читается из переменных окружения и файла .env."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load_env(path: Path | None = None) -> None:
    """Минимальный разбор .env: строки KEY=VALUE. Уже заданные переменные не перезаписываются."""
    path = path or ROOT / ".env"
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if key and key not in os.environ:
            os.environ[key] = value


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, "") or default)
    except ValueError:
        return default


def _float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, "") or default)
    except ValueError:
        return default


@dataclass
class Settings:
    provider: str = "gemini"
    model: str = "auto"
    api_key: str = ""
    base_url: str = ""
    mode: str = "full"  # full | fast
    batch_size: int = 6
    concurrency: int = 2
    timeout: int = 180
    max_retries: int = 4
    min_interval: float = 0.0  # пауза между запросами, сек (для бесплатных тарифов)
    cache: bool = False
    cache_dir: Path = ROOT / ".reqcheck_cache"
    local_engine: str = ""
    max_doc_chars: int = 120_000
    thinking_level: str = "medium"  # Gemini 3+: Lite по умолчанию почти не рассуждает

    @classmethod
    def from_env(cls) -> "Settings":
        env = os.environ
        provider = (env.get("LLM_PROVIDER") or "").strip().lower()
        if not provider:  # авто-выбор по тому, какой ключ задан
            if env.get("GEMINI_API_KEY"):
                provider = "gemini"
            elif env.get("OPENAI_API_KEY") or env.get("OPENAI_BASE_URL"):
                provider = "openai"
            elif env.get("ANTHROPIC_API_KEY"):
                provider = "anthropic"
            elif (ROOT / "local" / "engine.py").is_file():
                provider = "local"
            else:
                provider = "gemini"
        s = cls(provider=provider)
        if provider == "gemini":
            s.api_key = env.get("GEMINI_API_KEY", "").strip()
            s.model = env.get("GEMINI_MODEL", "").strip() or "auto"
            s.base_url = env.get("GEMINI_BASE_URL", "").strip()
            level = env.get("GEMINI_THINKING_LEVEL", "medium").strip().lower()
            s.thinking_level = level if level in ("minimal", "low", "medium", "high", "") else "medium"
        elif provider == "openai":
            s.api_key = env.get("OPENAI_API_KEY", "").strip()
            s.model = env.get("OPENAI_MODEL", "").strip() or "gpt-4o-mini"
            s.base_url = env.get("OPENAI_BASE_URL", "").strip()
        elif provider == "anthropic":
            s.api_key = env.get("ANTHROPIC_API_KEY", "").strip()
            s.model = env.get("ANTHROPIC_MODEL", "").strip()
            s.base_url = env.get("ANTHROPIC_BASE_URL", "").strip()
        elif provider == "ollama":
            s.provider = "openai"
            s.base_url = (env.get("OLLAMA_BASE_URL", "http://localhost:11434").rstrip("/")) + "/v1"
            s.model = env.get("OLLAMA_MODEL", "").strip() or "qwen2.5:7b"
        else:  # local и любые собственные движки
            s.model = env.get("LLM_MODEL", "").strip() or "local"
        s.local_engine = env.get("REQCHECK_LOCAL_ENGINE", "").strip()
        s.mode = (env.get("REQCHECK_MODE") or "full").strip().lower()
        s.batch_size = max(1, _int("REQCHECK_BATCH_SIZE", 6))
        s.concurrency = max(1, _int("LLM_CONCURRENCY", 2))
        s.timeout = max(10, _int("LLM_TIMEOUT", 180))
        s.max_retries = max(0, _int("LLM_MAX_RETRIES", 4))
        s.min_interval = max(0.0, _float("LLM_MIN_INTERVAL", 0.0))
        s.cache = env.get("REQCHECK_CACHE", "").strip() in ("1", "true", "yes")
        return s
