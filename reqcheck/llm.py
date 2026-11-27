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


class _Unavailable(LLMError):
    """Модель перегружена, молчит или исчерпала дневную квоту: есть смысл попробовать другую."""


class _QuotaExhausted(_Unavailable):
    """Дневная квота: повтор и деление пакета не восстановят доступ."""


def log(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


def parse_json(text: str) -> Any:
    """Достаёт JSON-объект из ответа модели: терпит markdown-ограду и текст вокруг.

    Если ответ — список записей {"ключ": [ … ]}, в котором одна запись испорчена (неэкранированные кавычки
    в цитате, обрыв по длине), возвращает уцелевшие записи: потерять одну находку лучше, чем все.
    """
    s = (text or "").strip().lstrip("﻿")
    if not s:
        raise ValueError("пустой ответ")
    candidates = [s]  # сначала ответ целиком: ограда ``` может оказаться внутри цитаты, а не вокруг ответа
    fence = re.search(r"```(?:json|JSON)?\s*(.*?)```", s, re.S)
    if fence:
        candidates.append(fence.group(1).strip())
    for c in candidates:
        try:
            return json.loads(c)
        except ValueError:
            pass
    decoder = json.JSONDecoder()
    start = s.find("{")
    if start < 0:
        raise ValueError("в ответе нет JSON-объекта")
    out: dict[str, Any] = {}
    try:
        obj, stop = decoder.raw_decode(s, start)
    except ValueError:
        obj, stop = None, start
    if isinstance(obj, dict):
        # Сохраняем обычный корректный объект с пояснениями вокруг.
        if not re.search(r'"\w+"\s*:\s*\[', s[stop:]):
            return obj
        out.update(obj)

    # Восстанавливаем только целые записи списков верхнего уровня. Вложенный JSON
    # внутри повреждённой цитаты не должен становиться отдельной находкой.
    stack: list[tuple[str, int, str | None]] = []
    arrays: dict[int, str] = {}
    recovered = 0
    damaged = 0
    i = start
    while i < len(s):
        char = s[i]
        if char == '"':
            if not stack or (len(stack) == 1 and stack[0][0] == "{"):
                key = re.match(r'"(\w+)"\s*:\s*\[', s[i:])
                if key:
                    arrays[i + key.end() - 1] = key.group(1)
            i += 1
            while i < len(s):
                if s[i] == "\\":
                    i += 2
                    continue
                if s[i] == '"':
                    break
                i += 1
        elif char in "[{":
            name = arrays.get(i) if char == "[" else None
            stack.append((char, i, name))
            if name is not None:
                out.setdefault(name, [])
        elif stack and ((char == "}" and stack[-1][0] == "{") or
                        (char == "]" and stack[-1][0] == "[")):
            opening, pos, _ = stack.pop()
            if opening == "{" and stack and stack[-1][2] is not None:
                try:
                    item = json.loads(s[pos:i + 1])
                except ValueError:
                    damaged += 1
                else:
                    name = stack[-1][2]
                    if item not in out[name]:
                        out[name].append(item)
                    recovered += 1
        i += 1
    if not isinstance(obj, dict) and (not recovered or damaged > recovered):
        # Одной уцелевшей записи из десятков недостаточно для полного ревью:
        # ask_json запросит исправленный ответ вместо тихой потери требований.
        raise ValueError(f"повреждённый JSON: целых записей {recovered}, повреждённых {damaged}")
    log(f"  … ответ модели — повреждённый JSON, уцелело записей: {recovered}")
    return out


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
    cache_tag = ""  # ключ кэша вместо имени модели, если модель может смениться по ходу прогона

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
        h = hashlib.sha256(f"{self.provider}|{self.cache_tag or self.model}|{system}|{user}".encode("utf-8")).hexdigest()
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
            # Некоторые модели возвращают массив записей без внешнего объекта.
            # Универсальный ключ items терял все findings/reviews у проверяющих.
            task = re.search(r"(?:^|\n)TASK=(\w+)", user)
            task = task.group(1) if task else ""
            key = {"SEGMENT": "requirements", "INDIVIDUAL": "findings", "SET": "findings",
                   "CRITIC": "reviews", "CRITIC_VERIFY": "reviews", "QUESTIONS": "questions", "CASES": "cases",
                   "CLARIFY": "revisions"}.get(task, "items")
            if task.startswith("EXPERT_"):
                key = "checks" if any(isinstance(x, dict) and "defect" in x for x in data) else "findings"
            data = {key: data}
        if not isinstance(data, dict):
            raise LLMError(f"модель вернула не объект ({name})")
        return data

    # --- HTTP -------------------------------------------------------------
    def _http_json(self, url: str, payload: dict | None, headers: dict, method: str = "POST",
                   patience: int | None = None, timeout: int | None = None, retries: int | None = None) -> dict:
        """retries — сколько раз повторять запрос при сбое (по умолчанию LLM_MAX_RETRIES).

        patience — сколько из них тратить на перегруженную (5xx) или молчащую модель. Провайдер, у которого
        есть запасная модель, передаёт 0: перейти на другую модель быстрее, чем ждать эту.
        """
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
        retries = self.s.max_retries if retries is None else max(retries, 0)
        soft = retries if patience is None else min(max(patience, 0), retries)
        last = ""
        for attempt in range(retries + 1):
            req = urllib.request.Request(
                url, data=data, method=method, headers={"Content-Type": "application/json", **headers}
            )
            try:
                with urllib.request.urlopen(req, timeout=timeout or self.s.timeout) as resp:
                    return json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as e:
                body = e.read().decode("utf-8", "replace")
                last = f"HTTP {e.code}: {' '.join(body.split())[:400]}"
                low = body.lower()
                if e.code in (401, 403) or (e.code == 400 and "api key" in low):
                    raise LLMFatal(f"{last}\nПроверьте ключ LLM в файле .env.") from None
                if e.code == 404:
                    raise _ModelNotFound(last) from None
                if e.code == 429 and re.search(r"per[_ -]?day|limit:\s*0\b", low):
                    raise _QuotaExhausted(last) from None
                overloaded = e.code in (500, 502, 503, 504, 529)
                if e.code in (408, 409, 425, 429, 500, 502, 503, 504, 529) \
                        and attempt < (soft if overloaded else retries):
                    wait = _retry_wait(e.headers.get("Retry-After"), body, attempt)
                    log(f"  … HTTP {e.code} — повтор через {wait:.0f} с")
                    time.sleep(wait)
                    continue
                raise (_Unavailable if overloaded else LLMError)(last) from None
            except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
                silent = isinstance(e, TimeoutError) or isinstance(getattr(e, "reason", None), TimeoutError)
                last = f"сеть: {e}"
                if attempt < (soft if silent else retries):
                    wait = min(2.0 * (2 ** attempt), 30.0)
                    log(f"  … {last} — повтор через {wait:.0f} с")
                    time.sleep(wait)
                    continue
                raise (_Unavailable if silent else LLMError)(last) from None
        raise LLMError(last or "неизвестная ошибка HTTP")


def _why(e: Exception) -> str:
    """Короткая причина отказа модели для журнала: «HTTP 429, дневная квота», «HTTP 503», «таймаут»."""
    text = str(e)
    m = re.match(r"HTTP (\d+)", text)
    if not m:
        return "таймаут" if "timed out" in text else text[:60]
    low = text.lower()
    if m.group(1) == "429":
        return "HTTP 429, дневная квота исчерпана" if "perday" in low or "per day" in low else "HTTP 429, лимит запросов"
    if m.group(1) == "503":
        return "HTTP 503, модель перегружена"
    if m.group(1) == "404":
        return "HTTP 404, модель снята с обслуживания или не найдена"
    return f"HTTP {m.group(1)}"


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
    PROBE_TIMEOUT = 20  # с: исправная модель отвечает на «ping» за несколько секунд

    def __init__(self, settings: Settings, trace: Trace | None = None):
        super().__init__(settings, trace)
        if not settings.api_key:
            raise LLMFatal(
                "Не задан GEMINI_API_KEY. Получите бесплатный ключ на https://aistudio.google.com/ "
                "и впишите его в файл .env (см. .env.example)."
            )
        self.base = (settings.base_url or "https://generativelanguage.googleapis.com").rstrip("/")
        self._json_mode = True
        self._auto = self.model in ("", "auto")
        self._ranked: list[str] = []  # модели, доступные ключу, от лучшей к худшей
        self._down: list[str] = []  # модели, которые в этом прогоне не ответили
        self._probed = False
        self._model_lock = threading.Lock()
        if self._auto:
            self._ranked = self._list_models()
            self.model = self._ranked[0] if self._ranked else "gemini-flash-latest"
        self.cache_tag = f"{'auto' if self._auto else self.model}|thinking={settings.thinking_level or 'default'}"

    @property
    def label(self) -> str:
        note = f" (не ответили: {', '.join(self._down)})" if self._down else ""
        thinking = f", рассуждение: {self.s.thinking_level}" if self.s.thinking_level else ""
        return f"{self.provider}: {self.model}{thinking}{note}"

    def _headers(self) -> dict:
        return {"x-goog-api-key": self.s.api_key}

    def _list_models(self) -> list[str]:
        """Модели, доступные ключу, от лучшей к худшей: имена моделей у Google часто меняются."""
        try:
            data = self._http_json(f"{self.base}/v1beta/models?pageSize=1000", None, self._headers(), "GET")
        except LLMFatal:
            raise
        except LLMError:
            return []
        ranked: list[tuple[tuple, str]] = []
        for m in as_list(data.get("models")):
            if not isinstance(m, dict):
                continue
            name = str(m.get("name", "")).split("/")[-1]
            if "generateContent" not in (m.get("supportedGenerationMethods") or []):
                continue
            mm = re.fullmatch(r"gemini-(\d+(?:\.\d+)?)-(flash|pro)(-lite)?(-preview)?", name)
            if not mm:
                continue
            # сначала flash (он есть в бесплатном тарифе), не lite, самая новая версия, не preview.
            # Список нужен целиком: у старших моделей бесплатная квота — десятки запросов в сутки,
            # одного-двух прогонов хватает, чтобы её выбрать, и агент идёт по списку дальше.
            ranked.append(((mm.group(2) == "flash", mm.group(3) is None, float(mm.group(1)), mm.group(4) is None), name))
        return [name for _, name in sorted(ranked, reverse=True)]

    def _probe(self) -> None:
        """Режим auto: перед первым запросом находит модель, которая отвечает прямо сейчас.

        Самая новая модель бывает перегружена и молчит; без пробы настоящий запрос ждал бы её полный таймаут.
        """
        with self._model_lock:  # остальные потоки ждут здесь, пока проба не закончится
            if self._probed:
                return
            try:
                payload = {"contents": [{"role": "user", "parts": [{"text": "ping"}]}]}
                for name in list(self._ranked):
                    try:
                        self._http_json(f"{self.base}/v1beta/models/{name}:generateContent", payload, self._headers(),
                                        timeout=min(self.PROBE_TIMEOUT, self.s.timeout), retries=0)
                    except (_ModelNotFound, _Unavailable) as e:
                        self._down.append(name)
                        log(f"  … модель {name} сейчас не отвечает ({_why(e)})")
                        continue
                    except LLMFatal:
                        raise
                    except LLMError:
                        pass  # сбой не из-за модели (лимит в минуту, сеть): с ним разберётся обычный запрос
                    self.model = name
                    return
                if self._ranked:
                    raise LLMFatal("Gemini: все доступные модели сейчас недоступны; повторите прогон позже")
            finally:
                self._probed = True

    def _has_spare(self, model: str) -> bool:
        return self._auto and any(n != model and n not in self._down for n in self._ranked)

    def _switch_from(self, bad: str) -> str:
        """Помечает модель неответившей и выбирает следующую по списку. Пустая строка — запасных нет."""
        with self._model_lock:
            if bad not in self._down:
                self._down.append(bad)
            if self.model != bad:  # другой поток уже переключил модель
                return self.model
            if not self._ranked:
                self._ranked = self._list_models()
            for name in self._ranked:
                if name not in self._down:
                    self.model = name
                    return name
            return ""

    def _send(self, system: str, user: str) -> str:
        if self._auto and not self._probed:
            self._probe()
        for _ in range(len(self._ranked) + 4):
            model = self.model
            cfg: dict[str, Any] = {"temperature": 0}
            version = re.match(r"gemini-(\d+)", model)
            if self.s.thinking_level and version and int(version.group(1)) >= 3:
                cfg["thinkingConfig"] = {"thinkingLevel": self.s.thinking_level.upper()}
            if self._json_mode:
                cfg["responseMimeType"] = "application/json"
            payload = {
                "systemInstruction": {"parts": [{"text": system}]},
                "contents": [{"role": "user", "parts": [{"text": user}]}],
                "generationConfig": cfg,
            }
            url = f"{self.base}/v1beta/models/{model}:generateContent"
            try:
                # пока есть запасная модель, перегруженную не ждём: сразу переходим на следующую
                data = self._http_json(url, payload, self._headers(), patience=0 if self._has_spare(model) else None)
            except (_ModelNotFound, _Unavailable) as e:
                missing = isinstance(e, _ModelNotFound)
                # устаревшее имя модели исправляем всегда, а перегруженную модель подменяем только в режиме auto:
                # модель, которую пользователь закрепил в .env, молча не меняется
                new = self._switch_from(model) if (missing or self._auto) else ""
                if new:
                    log(f"  … модель {model} недоступна ({_why(e)}), переключаюсь на {new}")
                    continue
                if missing:
                    raise LLMFatal(f"Модель {model} не найдена. Укажите GEMINI_MODEL в .env. {e}") from None
                if isinstance(e, _QuotaExhausted):
                    raise LLMFatal(f"Дневная квота Gemini исчерпана; продолжение прогона невозможно. {e}") from None
                raise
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
