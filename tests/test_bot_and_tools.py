"""Telegram-бот (с поддельным API) и инструменты оценки."""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

from reqcheck import pipeline  # noqa: E402
from reqcheck.bot import Bot, multipart  # noqa: E402
from reqcheck.config import Settings  # noqa: E402
from tests.fake_engine import FakeLLM  # noqa: E402

DOC = ROOT / "docs" / "requirements.md"


class FakeAPI:
    def __init__(self):
        self.sent, self.docs = [], []

    def call(self, method, **params):
        self.sent.append((method, params))
        return {"result": {}}

    def download(self, file_id):
        return DOC.read_bytes()

    def send_document(self, chat_id, path, caption=""):
        self.docs.append((chat_id, Path(path).read_text(encoding="utf-8")))


def _bot(tmp_path, allowed):
    s = Settings(provider="local", model="offline-stub")

    def run(files, out, settings):
        return pipeline.run(files, out, settings, llm=FakeLLM(settings))

    return Bot(FakeAPI(), s, allowed, tmp_path, run=run)


def test_bot_checks_document_and_sends_report(tmp_path):
    bot = _bot(tmp_path, {7})
    bot.handle({"message": {"chat": {"id": 7}, "document": {"file_id": "f", "file_name": "requirements.md", "file_size": 10}}})
    assert "Файлов к проверке: 1" in bot.api.sent[-1][1]["text"]
    bot.handle({"message": {"chat": {"id": 7}, "text": "/check"}})
    texts = [p["text"] for m, p in bot.api.sent if m == "sendMessage"]
    assert any("ИТОГ" in t for t in texts)
    assert bot.api.docs and "## 7. Уточняющие вопросы к автору ТЗ" in bot.api.docs[0][1]


def test_bot_refuses_unknown_chat_and_bad_files(tmp_path):
    bot = _bot(tmp_path, {7})
    bot.handle({"message": {"chat": {"id": 99}, "document": {"file_id": "f", "file_name": "a.md"}}})
    assert "Id этого чата: 99" in bot.api.sent[-1][1]["text"] and not list(tmp_path.rglob("a.md"))
    bot.handle({"message": {"chat": {"id": 7}, "document": {"file_id": "f", "file_name": "virus.exe"}}})
    assert "не поддерживается" in bot.api.sent[-1][1]["text"]
    bot.handle({"message": {"chat": {"id": 7}, "document": {"file_id": "f", "file_name": "../../evil.md", "file_size": 1}}})
    assert (tmp_path / "7" / "in" / "evil.md").is_file()  # имя очищено, файл остался внутри рабочей папки
    bot.handle({"message": {"chat": {"id": 7}, "text": "/check"}})  # проверка без падений
    bot.handle({"message": {"chat": {"id": 7}, "text": "/check"}})
    assert "Сначала пришлите документ" in bot.api.sent[-1][1]["text"]


def test_multipart_body():
    body, ctype = multipart({"chat_id": "1"}, "document", "отчёт.md", "текст".encode("utf-8"))
    assert ctype.startswith("multipart/form-data; boundary=") and "текст".encode("utf-8") in body
    assert body.endswith(b"--\r\n")


def test_strict_score_rejects_paragraph_sized_quotes(tmp_path, capsys):
    import score

    assert score.quote_hit("блокировка вступает в силу сразу", "Клиент блокирует карту; блокировка вступает в силу сразу.")
    assert not score.quote_hit("совсем другой текст про переводы и лимиты", "блокировка вступает в силу сразу")
    assert not score.quote_hit(" ".join(f"слово{i}" for i in range(80)) + " вступает в силу сразу", "вступает в силу сразу")

    labels, reports = tmp_path / "labels", tmp_path / "reports"
    labels.mkdir(), reports.mkdir()
    (labels / "A.json").write_text(json.dumps({"doc_id": "A", "quality": "bad", "format": "docx", "defects": [
        {"type": "vague_wording", "criterion": "unambiguous", "severity": "major", "scope": "requirement",
         "quote": "Перевод выполняется быстро.", "fragment": "быстро", "related": []},
        {"type": "missing_version", "criterion": "modifiable", "severity": "minor", "scope": "document",
         "quote": "—", "fragment": "—", "related": []},
        {"type": "tbd_placeholder", "criterion": "complete", "severity": "critical", "scope": "requirement",
         "quote": "Лимит TBD.", "fragment": "TBD", "related": []}]}, ensure_ascii=False), encoding="utf-8")
    (labels / "B.json").write_text(json.dumps({"doc_id": "B", "quality": "excellent", "defects": []}), encoding="utf-8")
    (reports / "A.json").write_text(json.dumps({"quality_class": "bad", "verdict": "no", "defects": [
        {"severity": "major", "criterion": "unambiguous", "anchors": [{"quote": "Перевод выполняется быстро"}]},
        {"severity": "minor", "criterion": "modifiable", "anchors": [{"quote": "Версия | —"}]}]}, ensure_ascii=False), encoding="utf-8")
    (reports / "B.json").write_text(json.dumps({"quality_class": "normal", "verdict": "conditional", "defects": [
        {"severity": "major", "criterion": "complete", "anchors": [{"quote": "что-то"}]}]}, ensure_ascii=False), encoding="utf-8")
    assert score.main(["--labels", str(labels), "--reports", str(reports), "--json", str(tmp_path / "s.json")]) == 0
    s = json.loads((tmp_path / "s.json").read_text(encoding="utf-8"))
    assert s["recall"]["all"] == [2, 3] and s["false_alarms_excellent"] == {"major": 1}
    assert s["quality_confusion"]["excellent"] == {"normal": 1}


def test_public_repo_has_no_secrets_or_private_engine():
    """В публичный репозиторий не должны попадать ключи и личный локальный движок."""
    import subprocess

    try:
        tracked = subprocess.run(["git", "-C", str(ROOT), "ls-files"], capture_output=True, text=True, timeout=20).stdout.split("\n")
    except (OSError, subprocess.SubprocessError):
        return
    assert not any(f == ".env" or f.startswith(("local/", ".claude/")) or f in ("CLAUDE.md",) for f in tracked)
    ignore = (ROOT / ".gitignore").read_text(encoding="utf-8")
    assert ".env" in ignore and "local/" in ignore
    example = (ROOT / ".env.example").read_text(encoding="utf-8")
    assert "GEMINI_API_KEY=\n" in example  # в примере ключ пустой


def test_train_score_never_reads_test_labels(tmp_path, monkeypatch):
    import score

    dataset, reports = tmp_path / "dataset", tmp_path / "reports"
    labels = dataset / "labels"
    labels.mkdir(parents=True)
    reports.mkdir()
    (dataset / "split.csv").write_text("doc_id,split\nA,train\nB,test\n", encoding="utf-8")
    (labels / "A.json").write_text(json.dumps({"doc_id": "A", "quality": "excellent", "defects": []}), encoding="utf-8")
    (labels / "B.json").write_text("must never be opened", encoding="utf-8")
    (reports / "A.json").write_text(json.dumps({"quality_class": "excellent", "verdict": "yes", "defects": []}), encoding="utf-8")
    original = Path.read_text

    def guarded(path, *args, **kwargs):
        assert path != labels / "B.json", "train scoring opened a test answer key"
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", guarded)
    assert score.main(["--dataset", str(dataset), "--split", "train", "--reports", str(reports)]) == 0


def test_explicit_document_selection_still_respects_dataset_split(tmp_path, monkeypatch):
    import eval_dataset

    dataset = tmp_path / "dataset"
    dataset.mkdir()
    (dataset / "split.csv").write_text("doc_id,split\nA,train\nB,test\n", encoding="utf-8")
    (dataset / "manifest.csv").write_text("doc_id,quality,format,file\nB,bad,docx,hidden.docx\n", encoding="utf-8")
    monkeypatch.setattr(eval_dataset, "load_env", lambda: None)
    assert eval_dataset.main(["--dataset", str(dataset), "--split", "train", "--only", "B",
                              "--out", str(tmp_path / "out")]) == 0
    assert not list((tmp_path / "out").iterdir())
