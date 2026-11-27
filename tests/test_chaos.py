"""Модель отвечает криво — прогон не должен падать и не должен пропускать мусор в отчёт."""

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from reqcheck import pipeline  # noqa: E402
from reqcheck.config import Settings  # noqa: E402
from reqcheck.llm import BaseLLM, LLMError  # noqa: E402

DOC = ROOT / "docs" / "requirements.md"


class ChaosLLM(BaseLLM):
    provider = "chaos"

    def _send(self, system, user):
        task = re.search(r"TASK=(\w+)", user).group(1)
        if task == "SEGMENT":
            return json.dumps({"requirements": [
                "строка вместо объекта", None,
                {"doc_id": 5, "line_start": "37", "line_end": None, "quote": None, "summary": 12, "kind": None},
                {"line_start": [38], "quote": ["Месяц определяется"], "summary": {"a": 1}},
                {"kind": "что-то", "line_start": 39, "line_end": 9999, "quote": "Когда расходы переходят от суммы ниже порога"},
                {"line_start": -4, "line_end": "x", "quote": "Сервис передаёт push на отправку"},
            ]}, ensure_ascii=False)
        if task == "INDIVIDUAL":
            if "R-01" in user.split("ВЕСЬ ДОКУМЕНТ")[0]:
                return "```json\n" + json.dumps({"findings": [
                    {"rid": 5, "criterion": None, "severity": "High", "quote": 123, "problem": None},
                    "мусор", None,
                    {"rid": "R-01", "criterion": "Проверяемость", "severity": "КРИТИЧНО", "quote": "Держатель активной карты KZT",
                     "problem": "Достаточно длинное описание настоящей проблемы.", "fix": None, "question": ["почему?"]},
                ]}, ensure_ascii=False) + "\n```\nНадеюсь, это поможет!"
            return json.dumps({"findings": "нет нарушений"}, ensure_ascii=False)
        if task == "SET":
            return json.dumps({"result": {"findings": [{"quote": "x"}]}})
        if task.startswith("EXPERT"):
            key = task.split("_", 1)[1]
            if key == "API":
                raise LLMError("сервер недоступен")
            if key == "TERMS":
                return "[]"
            if key == "NFR":
                return "Извините, я не могу помочь с этим запросом."
            return json.dumps({"findings": None})
        if task == "CRITIC":
            return json.dumps({"reviews": [{"did": "D-999", "verdict": "confirm"}, "мусор",
                                           {"did": "D-001", "verdict": "удалить"},
                                           {"did": "D-001", "verdict": "downgrade", "severity": "critical"},
                                           {"did": "D-002", "verdict": "upgrade", "severity": 7}]}, ensure_ascii=False)
        if task == "QUESTIONS":
            return json.dumps({"questions": [{"text": None}, 42,
                                             {"text": "Какой срок отправки push считать допустимым?", "options": "да/нет",
                                              "priority": 1, "quote": None, "defect_ids": "D-001", "role": None, "why": []}]},
                              ensure_ascii=False)
        if task == "CASES":
            return json.dumps({"cases": {"req": "R-01"}})
        return "{}"


def test_pipeline_survives_malformed_model_output(tmp_path):
    s = Settings(provider="local", model="chaos", concurrency=3)
    report = tmp_path / "r.md"
    res = pipeline.run([DOC], report, s, llm=ChaosLLM(s))
    text = report.read_text(encoding="utf-8")
    data = json.loads(report.with_suffix(".json").read_text(encoding="utf-8"))
    assert res.requirements and all(1 <= r.line_start <= r.line_end <= 198 for r in res.requirements)
    assert any(d.severity == "critical" and d.criterion == "verifiable" for d in res.active)  # «КРИТИЧНО», «Проверяемость» поняты
    assert any("не отработал" in step for step in res.stats.failed_steps)  # упавшие эксперты помечены в отчёте
    assert "⚠" in text and "## 6. Итог" in text
    assert "мусор" not in text and "Надеюсь" not in text
    for q in data["questions"]:
        assert isinstance(q["options"], list) and all(len(o) > 1 for o in q["options"])
    assert all(d["severity"] in ("critical", "major", "minor") for d in data["defects"])


def test_total_model_failure_gives_clear_error(tmp_path):
    class Dead(BaseLLM):
        provider = "dead"

        def _send(self, system, user):
            return "сегодня без JSON"

    s = Settings(provider="local", model="dead")
    res = pipeline.run([DOC], tmp_path / "r.md", s, llm=Dead(s))  # нарезка по явным ID + правила всё равно дают отчёт
    assert {r.doc_id for r in res.requirements} >= {"Ф-1", "Ф-2", "Ф-3", "Ф-4"}
    assert res.stats.failed_steps and (tmp_path / "r.md").is_file()
