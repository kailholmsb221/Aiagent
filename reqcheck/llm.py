"""Единственное место, где агент обращается к LLM.

Провайдеры: Gemini (по умолчанию, бесплатный ключ), любой OpenAI-совместимый API
(OpenAI, OpenRouter, Groq, Ollama, vLLM), Anthropic API и «local» — собственный движок
из файла local/engine.py (в git не попадает).
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import re
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from .config import ROOT, Settings


class LLMError(Exception):
    """Запрос к модели не удался; прогон может продолжиться без этого шага."""


class LLMFatal(LLMError):
    """Продолжать бессмысленно: нет ключа, неверный ключ, нет движка."""


class _ModelNotFound(LLMError):
    pass


def log(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


def parse_json(text: str) -> Any:
    """Достаёт JSON-объект из ответа модели: терпит markdown-ограду и текст вокруг."""
    s = (text or "").strip().lstrip("﻿")
    if not s:
        raise ValueError("пустой ответ")
    candidates = [s]
    fence = re.search(r"```(?:json|JSON)?\s*(.*?)```", s, re.S)
    if fence:
        candidates.insert(0, fence.group(1).strip())
    for c in candidates:
        try:
            return json.loads(c)
        except ValueError:
            pass
    decoder = json.JSONDecoder()
    for m in re.finditer(r"\{", s):
        try:
            obj, _ = decoder.raw_decode(s[m.start():])
        except ValueError:
            continue
        if isinstance(obj, dict):
            return obj
    raise ValueError("в ответе нет JSON-объекта")


def as_list(value) -> list:
    """Модель иногда возвращает null, строку или объект там, где по схеме список."""
    return value if isinstance(value, list) else []


class Trace:
    """Журнал всех запросов и ответов: доказывает, что отчёт сформировал агент."""

    def __init__(self, directory: Path | None):
        self.dir = directory
        self._n = 0
        self._lock = threading.Lock()
        if directory is not None:
            directory.mkdir(parents=True, exist_ok=True)
            for old in directory.glob("*.txt"):
                try:
                    old.unlink()
                except OSError:
                    pass

    def next(self, name: str) -> str:
        with self._lock:
            self._n += 1
            safe = re.sub(r"[^\w.-]+", "_", name, flags=re.U).strip("_")[:60]
            return f"{self._n:02d}_{safe}"

    def write(self, stem: str, kind: str, text: str) -> None:
        if self.dir is None:
            return
        try:
            (self.dir / f"{stem}.{kind}.txt").write_text(text, encoding="utf-8")
        except OSError:
            pass


class BaseLLM:
    """Общая обвязка: журнал, кэш, пауза между запросами, разбор JSON.

    Наследнику достаточно реализовать один метод: _send(system, user) -> str.
    """

    provider = "base"

    def __init__(self, settings: Settings, trace: Trace | None = None):
        self.s = settings
        self.model = settings.model
        self.trace = trace or Trace(None)
        self.requests = 0
        self.cache_hits = 0
        self._lock = threading.Lock()
        self._last_call = 0.0

    @property
    def label(self) -> str:
        return f"{self.provider}: {self.model}"

    def _send(self, system: str, user: str) -> str:  # pragma: no cover - интерфейс
        raise NotImplementedError

    # --- служебное -------------------------------------------------------
    def _throttle(self) -> None:
        if self.s.min_interval <= 0:
            return
        with self._lock:
            wait = self._last_call + self.s.min_interval - time.time()
            self._last_call = max(time.time(), self._last_call + self.s.min_interval)
        if wait > 0:
            time.sleep(wait)

    def _cache_path(self, system: str, user: str) -> Path:
        h = hashlib.sha256(f"{self.provider}|{self.model}|{system}|{user}".encode("utf-8")).hexdigest()
        return self.s.cache_dir / f"{h}.txt"

    def ask_text(self, name: str, system: str, user: str) -> str:
        stem = self.trace.next(name)
        self.trace.write(stem, "prompt", f"### SYSTEM\n{system}\n\n### USER\n{user}")
        cached = self._cache_path(system, user) if self.s.cache else None
        if cached is not None and cached.is_file():
            text = cached.read_text(encoding="utf-8")
            with self._lock:
                self.cache_hits += 1
        else:
            self._throttle()
            with self._lock:
                self.requests += 1
            text = self._send(system, user)
            if cached is not None and text.strip():
                cached.parent.mkdir(parents=True, exist_ok=True)
                cached.write_text(text, encoding="utf-8")
        self.trace.write(stem, "response", text)
        return text

    def ask_json(self, name: str, system: str, user: str) -> dict:
        text = self.ask_text(name, system, user)
        try:
            data = parse_json(text)
        except ValueError as first:
            repair = (
                user
                + f"\n\nПредыдущий ответ не разобрался как JSON ({first}). "
                "Верни ТОЛЬКО корректный JSON-объект по схеме: без пояснений, без markdown."
            )
            text = self.ask_text(name + "_repair", system, repair)
            try:
                data = parse_json(text)
            except ValueError as second:
                raise LLMError(f"модель не вернула JSON ({name}): {second}") from None
        if isinstance(data, list):
            data = {"items": data}
        if not isinstance(data, dict):
            raise LLMError(f"модель вернула не объект ({name})")
        return data

    # --- HTTP -------------------------------------------------------------
    def _http_json(self, url: str, payload: dict | None, headers: dict, method: str = "POST") -> dict:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
        last = ""
        for attempt in range(self.s.max_retries + 1):
            req = urllib.request.Request(
                url, data=data, method=method, headers={"Content-Type": "application/json", **headers}
            )
            try:
                with urllib.request.urlopen(req, timeout=self.s.timeout) as resp:
                    return json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as e:
                body = e.read().decode("utf-8", "replace")
                last = f"HTTP {e.code}: {' '.join(body.split())[:400]}"
                low = body.lower()
                if e.code in (401, 403) or (e.code == 400 and "api key" in low):
                    raise LLMFatal(f"{last}\nПроверьте ключ LLM в файле .env.") from None
                if e.code == 404:
                    raise _ModelNotFound(last) from None
                if e.code in (408, 409, 425, 429, 500, 502, 503, 504, 529) and attempt < self.s.max_retries:
                    wait = _retry_wait(e.headers.get("Retry-After"), body, attempt)
                    log(f"  … HTTP {e.code} — повтор через {wait:.0f} с")
                    time.sleep(wait)
                    continue
                raise LLMError(last) from None
            except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
                last = f"сеть: {e}"
                if attempt < self.s.max_retries:
                    wait = min(2.0 * (2 ** attempt), 30.0)
                    log(f"  … {last} — повтор через {wait:.0f} с")
                    time.sleep(wait)
                    continue
                raise LLMError(last) from None
        raise LLMError(last or "неизвестная ошибка HTTP")


def _retry_wait(retry_after: str | None, body: str, attempt: int) -> float:
    if retry_after:
        try:
            return min(float(retry_after) + 1.0, 90.0)
        except ValueError:
            pass
    m = re.search(r'retryDelay"\s*:\s*"(\d+(?:\.\d+)?)s', body)
    if m:
        return min(float(m.group(1)) + 1.0, 90.0)
    return min(5.0 * (2 ** attempt), 60.0)


# --- Gemini ---------------------------------------------------------------
class GeminiLLM(BaseLLM):
    provider = "gemini"

    def __init__(self, settings: Settings, trace: Trace | None = None):
        super().__init__(settings, trace)
        if not settings.api_key:
            raise LLMFatal(
                "Не задан GEMINI_API_KEY. Получите бесплатный ключ на https://aistudio.google.com/ "
                "и впишите его в файл .env (см. .env.example)."
            )
        self.base = (settings.base_url or "https://generativelanguage.googleapis.com").rstrip("/")
        self._json_mode = True
        if self.model in ("", "auto"):
            self.model = self._pick_model() or "gemini-2.5-flash"

    def _headers(self) -> dict:
        return {"x-goog-api-key": self.s.api_key}

    def _pick_model(self) -> str:
        """Сам выбирает свежую Flash-модель из списка доступных ключу: имена моделей часто меняются."""
        try:
            data = self._http_json(f"{self.base}/v1beta/models?pageSize=1000", None, self._headers(), "GET")
        except LLMFatal:
            raise
        except LLMError:
            return ""
        best: tuple[tuple, str] | None = None
        for m in data.get("models", []):
            name = str(m.get("name", "")).split("/")[-1]
            if "generateContent" not in (m.get("supportedGenerationMethods") or []):
                continue
            mm = re.fullmatch(r"gemini-(\d+(?:\.\d+)?)-(flash|pro)(-lite)?", name)
            if not mm:
                continue
            # предпочитаем flash (он есть в бесплатном тарифе), не lite, самую новую версию
            rank = (mm.group(2) == "flash", mm.group(3) is None, float(mm.group(1)))
            if best is None or rank > best[0]:
                best = (rank, name)
        return best[1] if best else ""

    def _send(self, system: str, user: str) -> str:
        for _ in range(3):
            cfg: dict[str, Any] = {"temperature": 0}
            if self._json_mode:
                cfg["responseMimeType"] = "application/json"
            payload = {
                "systemInstruction": {"parts": [{"text": system}]},
                "contents": [{"role": "user", "parts": [{"text": user}]}],
                "generationConfig": cfg,
            }
            url = f"{self.base}/v1beta/models/{self.model}:generateContent"
            try:
                data = self._http_json(url, payload, self._headers())
            except _ModelNotFound as e:
                new = self._pick_model()
                if new and new != self.model:
                    log(f"  … модель {self.model} недоступна, переключаюсь на {new}")
                    self.model = new
                    continue
                raise LLMFatal(f"Модель {self.model} не найдена. Укажите GEMINI_MODEL в .env. {e}") from None
            except LLMFatal:
                raise
            except LLMError as e:
                if self._json_mode and "mime" in str(e).lower():
                    self._json_mode = False
                    continue
                raise
            cands = data.get("candidates") or []
            if not cands:
                raise LLMError(f"Gemini не вернул ответ: {json.dumps(data.get('promptFeedback', data), ensure_ascii=False)[:300]}")
            parts = (cands[0].get("content") or {}).get("parts") or []
            text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
            if not text.strip():
                raise LLMError(f"Gemini вернул пустой ответ (finishReason={cands[0].get('finishReason')})")
            return text
        raise LLMError("Gemini: не удалось получить ответ")


# --- OpenAI-совместимые ---------------------------------------------------
class OpenAILLM(BaseLLM):
    provider = "openai"

    def __init__(self, settings: Settings, trace: Trace | None = None):
        super().__init__(settings, trace)
        self.base = (settings.base_url or "https://api.openai.com/v1").rstrip("/")
        if not settings.api_key and "api.openai.com" in self.base:
            raise LLMFatal("Не задан OPENAI_API_KEY в файле .env.")
        self._optional = {"response_format": {"type": "json_object"}, "temperature": 0}

    def _send(self, system: str, user: str) -> str:
        headers = {"Authorization": f"Bearer {self.s.api_key}"} if self.s.api_key else {}
        for _ in range(3):
            payload = {
                "model": self.model,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
                **self._optional,
            }
            try:
                data = self._http_json(f"{self.base}/chat/completions", payload, headers)
            except _ModelNotFound as e:
                raise LLMFatal(f"Модель или адрес не найдены ({self.base}, {self.model}). {e}") from None
            except LLMFatal:
                raise
            except LLMError as e:
                # некоторые серверы не знают response_format или temperature — убираем и повторяем
                msg = str(e).lower()
                dropped = False
                for key in ("response_format", "temperature"):
                    if key in self._optional and key in msg:
                        self._optional.pop(key)
                        dropped = True
                if dropped:
                    continue
                raise
            try:
                return data["choices"][0]["message"]["content"] or ""
            except (KeyError, IndexError, TypeError):
                raise LLMError(f"неожиданный ответ API: {json.dumps(data, ensure_ascii=False)[:300]}") from None
        raise LLMError("OpenAI-совместимый API: не удалось получить ответ")


# --- Anthropic ------------------------------------------------------------
class AnthropicLLM(BaseLLM):
    provider = "anthropic"

    def __init__(self, settings: Settings, trace: Trace | None = None):
        super().__init__(settings, trace)
        if not settings.api_key:
            raise LLMFatal("Не задан ANTHROPIC_API_KEY в файле .env.")
        if not settings.model:
            raise LLMFatal("Укажите ANTHROPIC_MODEL в файле .env.")
        self.base = (settings.base_url or "https://api.anthropic.com").rstrip("/")

    def _send(self, system: str, user: str) -> str:
        headers = {"x-api-key": self.s.api_key, "anthropic-version": "2023-06-01"}
        payload = {
            "model": self.model,
            "max_tokens": 8192,
            "system": system,
            "messages": [{"role": "user", "content": user}],
        }
        try:
            data = self._http_json(f"{self.base}/v1/messages", payload, headers)
        except _ModelNotFound as e:
            raise LLMFatal(f"Модель {self.model} не найдена. {e}") from None
        return "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")


# --- фабрика --------------------------------------------------------------
def _load_local(settings: Settings, trace: Trace | None) -> BaseLLM:
    path = Path(settings.local_engine) if settings.local_engine else ROOT / "local" / "engine.py"
    if not path.is_file():
        raise LLMFatal(
            f"LLM_PROVIDER=local, но файла {path} нет. Положите туда свой движок "
            "(класс-наследник BaseLLM и функция make_llm) или выберите другого провайдера в .env."
        )
    spec = importlib.util.spec_from_file_location("reqcheck_local_engine", path)
    if spec is None or spec.loader is None:
        raise LLMFatal(f"Не удалось загрузить {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if not hasattr(module, "make_llm"):
        raise LLMFatal(f"В {path} нет функции make_llm(settings, trace)")
    return module.make_llm(settings, trace)


def make_llm(settings: Settings, trace: Trace | None = None) -> BaseLLM:
    p = settings.provider
    if p == "gemini":
        return GeminiLLM(settings, trace)
    if p == "openai":
        return OpenAILLM(settings, trace)
    if p == "anthropic":
        return AnthropicLLM(settings, trace)
    if p == "local":
        return _load_local(settings, trace)
    raise LLMFatal(f"Неизвестный LLM_PROVIDER={p!r}. Допустимо: gemini, openai, anthropic, ollama, local.")
