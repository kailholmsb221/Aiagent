"""HTTP-клиенты LLM проверяются на локальном сервере-заглушке: без сети и без ключа."""

import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from reqcheck.config import Settings  # noqa: E402
from reqcheck.llm import AnthropicLLM, GeminiLLM, LLMError, LLMFatal, OpenAILLM, parse_json  # noqa: E402


class Stub(BaseHTTPRequestHandler):
    log: list = []
    fail_once: set = set()

    def log_message(self, *a):  # тишина в выводе тестов
        pass

    def _reply(self, code, body, headers=None):
        raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        Stub.log.append(("GET", self.path, None, dict(self.headers)))
        if self.path.startswith("/v1beta/models"):
            if self.headers.get("x-goog-api-key") != "good":
                return self._reply(400, {"error": {"message": "API key not valid. Please pass a valid API key."}})
            return self._reply(200, {"models": [
                {"name": "models/gemini-9.9-flash-preview-tts", "supportedGenerationMethods": ["generateContent"]},
                {"name": "models/gemini-3.5-flash-lite", "supportedGenerationMethods": ["generateContent"]},
                {"name": "models/gemini-3.5-flash", "supportedGenerationMethods": ["generateContent"]},
                {"name": "models/gemini-3.8-flash", "supportedGenerationMethods": ["generateContent", "countTokens"]},
                {"name": "models/gemini-4.0-pro", "supportedGenerationMethods": ["generateContent"]},
                {"name": "models/text-embedding-9", "supportedGenerationMethods": ["embedContent"]},
            ]})
        self._reply(404, {})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))).decode("utf-8"))
        Stub.log.append(("POST", self.path, body, dict(self.headers)))
        if ":generateContent" in self.path:
            model = self.path.split("/models/")[1].split(":")[0]
            if model == "gemini-1.5-flash":
                return self._reply(404, {"error": {"message": "model is not found"}})
            if "quota" in Stub.fail_once:
                Stub.fail_once.discard("quota")
                return self._reply(429, {"error": {"details": [{"retryDelay": "0s"}]}})
            return self._reply(200, {"candidates": [{"content": {"parts": [
                {"text": "мысли", "thought": True}, {"text": "```json\n{\"ok\": true, \"модель\": \"%s\"}\n```" % model}]}}]})
        if self.path.endswith("/chat/completions"):
            if "response_format" in body:
                return self._reply(400, {"error": {"message": "Unknown parameter: response_format"}})
            return self._reply(200, {"choices": [{"message": {"content": "Вот ответ: {\"ok\": true}"}}]})
        if self.path.endswith("/v1/messages"):
            assert self.headers.get("x-api-key") == "k" and body["system"]
            return self._reply(200, {"content": [{"type": "text", "text": "{\"ok\": true}"}]})
        self._reply(404, {})


@pytest.fixture()
def base():
    Stub.log, Stub.fail_once = [], set()
    server = HTTPServer(("127.0.0.1", 0), Stub)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


def test_parse_json_variants():
    assert parse_json('{"a": 1}') == {"a": 1}
    assert parse_json('Ответ:\n```json\n{"a": [1, 2]}\n```\nконец') == {"a": [1, 2]}
    assert parse_json('пояснение {"a": {"b": "}"}} хвост') == {"a": {"b": "}"}}
    with pytest.raises(ValueError):
        parse_json("нет тут json")


def test_gemini_auto_picks_newest_flash_and_skips_thoughts(base):
    llm = GeminiLLM(Settings(provider="gemini", model="auto", api_key="good", base_url=base))
    assert llm.model == "gemini-3.8-flash"
    data = llm.ask_json("ping", "system text", "user text")
    assert data == {"ok": True, "модель": "gemini-3.8-flash"}
    method, path, body, headers = Stub.log[-1]
    assert body["systemInstruction"]["parts"][0]["text"] == "system text"
    assert body["generationConfig"]["responseMimeType"] == "application/json"
    assert {k.lower(): v for k, v in headers.items()}.get("x-goog-api-key") == "good" and "key=" not in path


def test_gemini_switches_model_on_404_and_retries_on_429(base):
    llm = GeminiLLM(Settings(provider="gemini", model="gemini-1.5-flash", api_key="good", base_url=base))
    Stub.fail_once.add("quota")
    assert llm.ask_json("ping", "s", "u")["ok"] is True
    assert llm.model == "gemini-3.8-flash"


def test_gemini_bad_or_missing_key_is_fatal(base):
    with pytest.raises(LLMFatal):
        GeminiLLM(Settings(provider="gemini", model="auto", api_key="", base_url=base))
    with pytest.raises(LLMFatal):
        GeminiLLM(Settings(provider="gemini", model="auto", api_key="bad", base_url=base))


def test_openai_compatible_drops_unsupported_params(base):
    llm = OpenAILLM(Settings(provider="openai", model="m", api_key="", base_url=base + "/v1"))
    assert llm.ask_json("ping", "s", "u") == {"ok": True}
    assert "response_format" not in Stub.log[-1][2]


def test_anthropic_client(base):
    llm = AnthropicLLM(Settings(provider="anthropic", model="m", api_key="k", base_url=base))
    assert llm.ask_json("ping", "s", "u") == {"ok": True}


def test_cache_avoids_second_request(base, tmp_path):
    s = Settings(provider="openai", model="m", api_key="", base_url=base + "/v1", cache=True)
    s.cache_dir = tmp_path
    llm = OpenAILLM(s)
    llm.ask_json("a", "s", "u")
    n = llm.requests
    llm.ask_json("a", "s", "u")
    assert llm.requests == n and llm.cache_hits == 1


def test_non_json_answer_is_reported_not_crashed(base):
    class Broken(OpenAILLM):
        def _send(self, system, user):
            return "извините, не могу"

    with pytest.raises(LLMError):
        Broken(Settings(provider="openai", model="m", base_url=base + "/v1")).ask_json("x", "s", "u")
