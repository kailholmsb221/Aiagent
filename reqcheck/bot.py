"""Telegram-бот поверх того же ядра, что и командная строка.

Запуск:   python -m reqcheck.bot
Настройка в .env:
    TELEGRAM_BOT_TOKEN=токен от @BotFather
    TELEGRAM_ALLOWED_CHATS=123456789        # id чатов через запятую

Как пользоваться: пришлите боту один или несколько документов (PDF, DOCX, XLSX, MD), затем /check.
Бот ответит коротким итогом и пришлёт отчёт файлом. Несколько файлов проверяются как комплект.
Команды: /check — проверить, /fast — быстрая проверка, /clear — забыть присланные файлы, /id — показать id чата.

Бот личный: пока чат не внесён в TELEGRAM_ALLOWED_CHATS, он только сообщает id чата и ничего не проверяет —
документы уходят в LLM под вашим ключом.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

from . import pipeline, report
from .config import Settings, load_env
from .llm import LLMError
from .loader import SUPPORTED, LoadError

API = "https://api.telegram.org"
MAX_FILE = 20 * 1024 * 1024  # ограничение Telegram на скачивание файла ботом


def multipart(fields: dict[str, str], file_field: str, filename: str, content: bytes) -> tuple[bytes, str]:
    boundary = "----reqcheck" + uuid.uuid4().hex
    parts: list[bytes] = []
    for k, val in fields.items():
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{val}\r\n'.encode("utf-8"))
    parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{file_field}"; filename="{filename}"\r\n'
                 f"Content-Type: application/octet-stream\r\n\r\n".encode("utf-8") + content + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode("utf-8"))
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


class TelegramAPI:
    def __init__(self, token: str):
        self.token = token

    def call(self, method: str, timeout: int = 70, **params) -> dict:
        req = urllib.request.Request(f"{API}/bot{self.token}/{method}", data=json.dumps(params).encode("utf-8"),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))

    def download(self, file_id: str) -> bytes:
        info = self.call("getFile", file_id=file_id)["result"]
        with urllib.request.urlopen(f"{API}/file/bot{self.token}/{info['file_path']}", timeout=120) as r:
            return r.read()

    def send_document(self, chat_id: int, path: Path, caption: str = "") -> None:
        body, ctype = multipart({"chat_id": str(chat_id), "caption": caption[:1000]}, "document", path.name, path.read_bytes())
        req = urllib.request.Request(f"{API}/bot{self.token}/sendDocument", data=body, headers={"Content-Type": ctype})
        urllib.request.urlopen(req, timeout=120).read()


class Bot:
    def __init__(self, api, settings: Settings, allowed: set[int], workdir: Path, run=pipeline.run):
        self.api, self.settings, self.allowed, self.workdir, self.run = api, settings, allowed, workdir, run

    def say(self, chat: int, text: str) -> None:
        for i in range(0, len(text), 3900):
            self.api.call("sendMessage", chat_id=chat, text=text[i:i + 3900])

    def folder(self, chat: int) -> Path:
        p = self.workdir / str(chat) / "in"
        p.mkdir(parents=True, exist_ok=True)
        return p

    def handle(self, update: dict) -> None:
        msg = update.get("message") or {}
        chat = (msg.get("chat") or {}).get("id")
        if chat is None:
            return
        text = (msg.get("text") or "").strip()
        if text.startswith("/id") or chat not in self.allowed:
            self.say(chat, f"Id этого чата: {chat}. Чтобы бот принимал от вас документы, добавьте его в "
                           "TELEGRAM_ALLOWED_CHATS в файле .env и перезапустите бота.")
            return
        doc = msg.get("document")
        if doc:
            name = Path(doc.get("file_name") or "document").name
            if Path(name).suffix.lower() not in SUPPORTED:
                self.say(chat, f"Формат файла «{name}» не поддерживается. Пришлите PDF, DOCX, XLSX или MD.")
                return
            if int(doc.get("file_size") or 0) > MAX_FILE:
                self.say(chat, f"Файл «{name}» больше 20 МБ — Telegram не отдаёт такие файлы ботам.")
                return
            (self.folder(chat) / name).write_bytes(self.api.download(doc["file_id"]))
            n = len(list(self.folder(chat).iterdir()))
            self.say(chat, f"Принял «{name}». Файлов к проверке: {n}. Пришлите ещё или отправьте /check.")
            return
        if text.startswith("/clear"):
            shutil.rmtree(self.workdir / str(chat), ignore_errors=True)
            self.say(chat, "Файлы удалены.")
        elif text.startswith(("/check", "/fast")):
            self.check(chat, fast=text.startswith("/fast"))
        else:
            self.say(chat, "Пришлите документ с требованиями (PDF, DOCX, XLSX, MD), затем /check. "
                           "Несколько файлов проверю как комплект. /fast — быстрая проверка, /clear — забыть файлы.")

    def check(self, chat: int, fast: bool = False) -> None:
        files = sorted(self.folder(chat).iterdir())
        if not files:
            self.say(chat, "Сначала пришлите документ.")
            return
        self.say(chat, f"Проверяю {len(files)} файл(ов). Это займёт несколько минут.")
        settings = Settings(**vars(self.settings))
        if fast:
            settings.mode = "fast"
        out = self.workdir / str(chat) / "out" / "report.md"
        try:
            result = self.run(files, out, settings)
        except (LoadError, LLMError) as e:
            self.say(chat, f"Не получилось: {e}")
            return
        self.say(chat, report.terminal_summary(result, Path(out.name), color=False))
        self.api.send_document(chat, out, "Полный отчёт")
        shutil.rmtree(self.folder(chat), ignore_errors=True)


def main() -> int:
    from . import console

    console.setup()
    load_env()
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        print("Не задан TELEGRAM_BOT_TOKEN в .env. Получите токен у @BotFather.", file=sys.stderr)
        return 2
    allowed = {int(x) for x in os.environ.get("TELEGRAM_ALLOWED_CHATS", "").replace(" ", "").split(",") if x.lstrip("-").isdigit()}
    bot = Bot(TelegramAPI(token), Settings.from_env(), allowed, Path(tempfile.mkdtemp(prefix="reqcheck_bot_")))
    print("Бот запущен. Остановить: Ctrl+C." + ("" if allowed else " TELEGRAM_ALLOWED_CHATS пуст: бот сообщит id чата по /id."))
    offset = 0
    while True:
        try:
            updates = bot.api.call("getUpdates", offset=offset, timeout=50).get("result", [])
        except KeyboardInterrupt:
            return 0
        except (urllib.error.URLError, OSError, ValueError) as e:
            print(f"Связь с Telegram: {e}", file=sys.stderr)
            time.sleep(5)
            continue
        for u in updates:
            offset = max(offset, u["update_id"] + 1)
            try:
                bot.handle(u)
            except KeyboardInterrupt:
                return 0
            except Exception as e:  # один сбой не должен останавливать бота
                print(f"Ошибка обработки сообщения: {e}", file=sys.stderr)


if __name__ == "__main__":
    sys.exit(main())
