"""HTTP-клиенты LLM проверяются на локальном сервере-заглушке: без сети и без ключа."""

import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from reqcheck.config import Settings  # noqa: E402
from reqcheck.llm import AnthropicLLM, GeminiLLM, LLMError, LLMFatal, OpenAILLM, parse_json  # noqa: E402


class Stub(BaseHTTPRequestHandler):
    log: list = []
    fail_once: set = set()
    down: dict = {}  # модель → код ошибки, «hang» (молчит дольше таймаута) или «daily» (дневная квота)

    def log_message(self, *a):  # тишина в выводе тестов
        pass

    def _reply(self, code, body, headers=None):
        raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
        try:
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
        except OSError:  # клиент не дождался ответа и закрыл соединение
            pass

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
            state = Stub.down.get(model)
            if state == "hang":
                time.sleep(2.5)
                return self._reply(200, {"candidates": []})
            if state == "daily":
                return self._reply(429, {"error": {"message": "You exceeded your current quota", "details": [
                    {"violations": [{"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"}]}, {"retryDelay": "40s"}]}})
            if state:
                return self._reply(state, {"error": {"message": "This model is currently experiencing high demand.",
                                                     "status": "UNAVAILABLE"}})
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
    Stub.log, Stub.fail_once, Stub.down = [], set(), {}
    server = ThreadingHTTPServer(("127.0.0.1", 0), Stub)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


def test_parse_json_variants():
    assert parse_json('{"a": 1}') == {"a": 1}
    assert parse_json('Ответ:\n```json\n{"a": [1, 2]}\n```\nконец') == {"a": [1, 2]}
    assert parse_json('пояснение {"a": {"b": "}"}} хвост') == {"a": {"b": "}"}}
    with pytest.raises(ValueError):
        parse_json("нет тут json")


@pytest.mark.parametrize("task,key", [("SEGMENT", "requirements"), ("INDIVIDUAL", "findings"),
                                     ("SET", "findings"), ("EXPERT_API", "checks"),
                                     ("CRITIC", "reviews"), ("QUESTIONS", "questions"), ("CASES", "cases")])
def test_bare_json_arrays_are_not_silently_lost(task, key):
    class ArrayLLM(OpenAILLM):
        def _send(self, system, user):
            return '[{"defect":true,"quote":"source"}]'

    llm = ArrayLLM(Settings(provider="openai", model="stub", base_url="http://localhost"))
    assert llm.ask_json("step", "system", f"TASK={task}\nrequest")[key] == [{"defect": True, "quote": "source"}]


def test_parse_json_keeps_valid_items_when_one_item_is_broken():
    # модель вставила в цитату блок кода с неэкранированными кавычками: ответ целиком — невалидный JSON
    broken = ('{"findings":[{"quote":"a","problem":"p1"},'
              '{"quote":"```json\\n{"result":"ERROR"}\\n```","problem":"p2"},{"quote":"c","problem":"p3"}]}')
    data = parse_json(broken)
    assert [f.get("problem") for f in data["findings"]] == ["p1", "p3"]
    cut = parse_json('{"requirements":[{"quote":"a"},{"quote":"b"},{"quote":"оборвано на полусло')
    assert cut == {"requirements": [{"quote": "a"}, {"quote": "b"}]}
    # ограда внутри цитаты не должна подменять собой корректный ответ
    assert parse_json('{"findings":[{"quote":"```json {\\"x\\": 1} ```","problem":"p"}]}')["findings"][0]["problem"] == "p"
    # два списка в одном ответе: записи раскладываются по своим ключам
    two = parse_json('{"worksheet":[{"check":1,"result":"он сказал "да""},{"check":2,"result":"ок"}],'
                     '"findings":[{"quote":"a","problem":"p1"},{"quote":"b","problem":"p2"}]}')
    assert two["worksheet"] == [{"check": 2, "result": "ок"}] and [f["problem"] for f in two["findings"]] == ["p1", "p2"]
    # модель закрыла объект раньше времени, и второй список остался «хвостом» после него
    early = parse_json('{"worksheet":[{"check":1}]}],"findings":[{"quote":"a","problem":"p1"},{"quote":"b","problem":"p2"}]}')
    assert early["worksheet"] == [{"check": 1}] and [f["problem"] for f in early["findings"]] == ["p1", "p2"]


def test_json_recovery_does_not_promote_nested_objects_or_hide_empty_lists():
    broken = ('{"checks":[{"quote":"он сказал "да"","anchors":[{"quote":"вложенная"}]},'
              '{"quote":"настоящая","defect":true}],"findings":[]}')
    assert parse_json(broken) == {"checks": [{"quote": "настоящая", "defect": True}], "findings": []}
    with pytest.raises(ValueError):
        parse_json('{"findings":[{"quote":"оборвано')


def test_json_with_most_records_damaged_requests_repair_instead_of_partial_review(base):
    class Damaged(OpenAILLM):
        def _send(self, system, user):
            if "Предыдущий ответ" in user:
                return '{"requirements":[{"quote":"first"},{"quote":"second"},{"quote":"third"}]}'
            return '{"requirements":[{"quote":"first",""},{"quote":"second",""},{"quote":"third"}]}'

    llm = Damaged(Settings(provider="openai", model="stub", base_url=base))
    result = llm.ask_json("segment", "system", "request")
    assert len(result["requirements"]) == 3
    assert llm.requests == 2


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


def _posts(since=0):
    return [path.split("/models/")[1].split(":")[0] for method, path, *_ in Stub.log[since:] if method == "POST"]


def test_gemini_auto_falls_back_when_newest_model_is_overloaded(base):
    Stub.down = {"gemini-3.8-flash": 503}
    llm = GeminiLLM(Settings(provider="gemini", model="auto", api_key="good", base_url=base))
    assert llm.model == "gemini-3.8-flash"
    assert llm.ask_json("ping", "s", "u")["модель"] == "gemini-3.5-flash"
    # проба перед первым запросом: перегруженную модель не ждём, сам запрос уходит уже в рабочую
    assert _posts() == ["gemini-3.8-flash", "gemini-3.5-flash", "gemini-3.5-flash"]
    assert "systemInstruction" not in Stub.log[-2][2] and Stub.log[-1][2]["systemInstruction"]
    assert llm.model == "gemini-3.5-flash" and "не ответили: gemini-3.8-flash" in llm.label
    n = len(Stub.log)
    llm.ask_json("ping", "s", "u2")
    assert _posts(n) == ["gemini-3.5-flash"]  # рабочая модель запомнена до конца прогона


def test_gemini_auto_falls_back_on_silent_model_and_on_daily_quota(base):
    Stub.down = {"gemini-3.8-flash": "hang", "gemini-3.5-flash": "daily"}
    llm = GeminiLLM(Settings(provider="gemini", model="auto", api_key="good", base_url=base, timeout=1))
    t = time.time()
    assert llm.ask_json("ping", "s", "u")["модель"] == "gemini-3.5-flash-lite"
    assert time.time() - t < 10  # один таймаут и ни одного ожидания по retryDelay
    assert llm._down == ["gemini-3.8-flash", "gemini-3.5-flash"]


def test_gemini_auto_switches_model_in_the_middle_of_a_run(base):
    llm = GeminiLLM(Settings(provider="gemini", model="auto", api_key="good", base_url=base))
    assert llm.ask_json("a", "s", "u1")["модель"] == "gemini-3.8-flash"
    Stub.down = {"gemini-3.8-flash": 503}  # модель перегрузилась после удачной пробы
    assert llm.ask_json("b", "s", "u2")["модель"] == "gemini-3.5-flash"
    assert llm.model == "gemini-3.5-flash"


def test_gemini_pinned_model_is_not_replaced_and_dead_models_give_error(base):
    Stub.down = {"gemini-3.8-flash": 503}
    pinned = GeminiLLM(Settings(provider="gemini", model="gemini-3.8-flash", api_key="good", base_url=base, max_retries=0))
    with pytest.raises(LLMError):
        pinned.ask_json("ping", "s", "u")
    assert pinned.model == "gemini-3.8-flash" and _posts() == ["gemini-3.8-flash"]  # закреплённую модель не подменяем

    Stub.down = {m: 503 for m in ("gemini-3.8-flash", "gemini-3.5-flash", "gemini-3.5-flash-lite", "gemini-4.0-pro")}
    auto = GeminiLLM(Settings(provider="gemini", model="auto", api_key="good", base_url=base, max_retries=0))
    with pytest.raises(LLMError):
        auto.ask_text("ping", "s", "u")
    assert len(auto._down) == 4
    assert _posts()[-4:] == ["gemini-3.8-flash", "gemini-3.5-flash", "gemini-3.5-flash-lite", "gemini-4.0-pro"]
    assert len(_posts()) == 5  # одна закреплённая модель и ровно одна проба каждой auto-модели


def test_cache_key_survives_model_switch(base, tmp_path):
    Stub.down = {"gemini-3.8-flash": 503}
    s = Settings(provider="gemini", model="auto", api_key="good", base_url=base, cache=True)
    s.cache_dir = tmp_path
    first = GeminiLLM(s)
    first.ask_json("a", "s", "u1")  # модель сменилась по ходу прогона
    first.ask_json("b", "s", "u2")
    second = GeminiLLM(s)  # новый прогон снова начинает с самой новой модели
    second.ask_json("a", "s", "u1")
    second.ask_json("b", "s", "u2")
    assert second.requests == 0 and second.cache_hits == 2


def test_gemini_sends_thinking_level_and_keeps_its_cache_separate(base, tmp_path):
    s = Settings(provider="gemini", model="gemini-3.5-flash-lite", api_key="good", base_url=base,
                 cache=True, cache_dir=tmp_path, thinking_level="medium")
    medium = GeminiLLM(s)
    medium.ask_json("a", "s", "u")
    assert Stub.log[-1][2]["generationConfig"]["thinkingConfig"] == {"thinkingLevel": "MEDIUM"}
    s.thinking_level = "high"
    high = GeminiLLM(s)
    high.ask_json("b", "s", "u")
    assert high.requests == 1 and high.cache_hits == 0
    assert "high" in high.label


def test_gemini_older_models_do_not_receive_unsupported_thinking_level(base):
    llm = GeminiLLM(Settings(provider="gemini", model="gemini-2.5-flash", api_key="good", base_url=base))
    llm.ask_json("a", "s", "u")
    assert "thinkingConfig" not in Stub.log[-1][2]["generationConfig"]


def test_gemini_bad_or_missing_key_is_fatal(base):
    with pytest.raises(LLMFatal):
        GeminiLLM(Settings(provider="gemini", model="auto", api_key="", base_url=base))
    with pytest.raises(LLMFatal):
        GeminiLLM(Settings(provider="gemini", model="auto", api_key="bad", base_url=base))


def test_pinned_daily_quota_stops_the_run_without_batch_retries(base):
    Stub.down = {"gemini-3.5-flash-lite": "daily"}
    llm = GeminiLLM(Settings(provider="gemini", model="gemini-3.5-flash-lite", api_key="good", base_url=base))
    with pytest.raises(LLMFatal, match="Дневная квота"):
        llm.ask_json("batch", "system", "request")
    assert _posts() == ["gemini-3.5-flash-lite"]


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
