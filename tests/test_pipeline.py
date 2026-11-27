"""Сквозной прогон без сети: поддельная модель, настоящий документ организаторов."""

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from reqcheck import pipeline  # noqa: E402
from reqcheck.cli import main  # noqa: E402
from reqcheck.config import Settings  # noqa: E402
from reqcheck.document import normalize  # noqa: E402
from tests.fake_engine import FAKE_QUOTE, FakeLLM  # noqa: E402

DOC = ROOT / "docs" / "requirements.md"


@pytest.fixture()
def settings(tmp_path):
    s = Settings(provider="local", model="offline-stub", concurrency=3)
    s.cache_dir = tmp_path / "cache"
    return s


def _run(tmp_path, settings, inputs=None, **kw):
    report = tmp_path / "out" / "report.md"
    res = pipeline.run(inputs or [DOC], report, settings, llm=FakeLLM(settings), **kw)
    return res, report


def test_report_has_all_sections_required_by_the_task(tmp_path, settings):
    res, report = _run(tmp_path, settings)
    text = report.read_text(encoding="utf-8")
    for section in ("## 1. Паспорт прогона", "## 2. Как агент нарезал требования", "## 3. Проверка каждого требования",
                    "## 4. Проверка всего набора требований", "## 5. Сводка",
                    "## 6. Итог: можно ли начинать разработку и тестирование", "## 7. Уточняющие вопросы к автору ТЗ"):
        assert section in text, section
    for field in ("Документ", "Дата прогона", "Модель", "Версия агента"):
        assert f"| {field} |" in text
    assert "requirements.md" in text and "offline-stub" in text
    assert report.with_suffix(".json").is_file()
    assert any((tmp_path / "out" / "report.trace").glob("*.prompt.txt"))


def test_every_defect_points_to_real_text(tmp_path, settings):
    res, report = _run(tmp_path, settings)
    doc_norm = normalize(DOC.read_text(encoding="utf-8"))
    data = json.loads(report.with_suffix(".json").read_text(encoding="utf-8"))
    assert data["defects"], "дефекты должны быть найдены"
    for d in data["defects"] + data["rejected"]:
        assert d["anchors"], d["did"]
        for a in d["anchors"]:
            assert 1 <= a["line_start"] <= a["line_end"] <= data["document"]["lines"]
            if a["verified"]:
                assert normalize(a["quote"])[:60] in doc_norm, a["quote"]
    assert FAKE_QUOTE not in report.read_text(encoding="utf-8")
    assert res.stats.dropped_unanchored >= 2  # выдуманные замечания и вопрос отброшены


def test_line_numbers_come_from_code_not_from_model(tmp_path, settings):
    res, _ = _run(tmp_path, settings)
    lines = DOC.read_text(encoding="utf-8").splitlines()
    for r in res.requirements:
        assert normalize(r.quote)[:30] in normalize(" ".join(lines[r.line_start - 1:r.line_end]))
    assert all(r.doc_id != "Ф-99" for r in res.requirements)  # выдуманное требование отброшено
    assert {"Ф-1", "Ф-2", "Ф-3", "Ф-4"} <= {r.doc_id for r in res.requirements}
    contradiction = next(d for d in res.active if d.criterion in ("correct", "consistent") and d.severity == "critical")
    assert {38, 64} <= {a.line_start for a in contradiction.anchors}
    assert len(contradiction.sources) >= 2  # одну проблему нашли две проверки — это один дефект


def test_verdict_is_decided_by_code(tmp_path, settings):
    res, _ = _run(tmp_path, settings)
    assert res.verdict == "no" and any(d.severity == "critical" for d in res.active)
    assert res.rejected, "критик должен отклонить хотя бы одно замечание"
    assert all(d.critic == "reject" for d in res.rejected)
    ids = [d.did for d in res.defects]
    assert len(ids) == len(set(ids))


def test_questions_are_anchored_and_ordered(tmp_path, settings):
    res, report = _run(tmp_path, settings)
    assert res.questions and res.questions[0].priority == "blocking"
    assert all(q.anchor is not None for q in res.questions)
    assert all("без привязки" not in q.text for q in res.questions)
    assert "Варианты ответа" in report.read_text(encoding="utf-8")


def test_rules_find_placeholder_and_get_for_write(tmp_path, settings):
    res, _ = _run(tmp_path, settings)
    by_source = {s for d in res.defects for s in d.sources}
    assert "Правило L02" in by_source  # «заполняются тестировщиками»
    assert "Правило L05" in by_source  # незаполненный чек-лист «Да / Нет»
    assert "Правило L07" in by_source  # сохранение через GET
    assert "Правило L06" in by_source  # версия и дата не заполнены


def test_interactive_answers_rewrite_requirements(tmp_path, settings):
    def ask(result):
        result.questions[0].answer = "К январю — по дате совершения"

    res, report = _run(tmp_path, settings, ask=ask)
    assert res.clarify and len(res.clarify["revisions"]) == 1
    text = report.read_text(encoding="utf-8")
    assert "Протокол уточнений" in text and "Ответ автора" in text


def test_fast_mode_skips_experts_and_critic(tmp_path, settings):
    settings.mode = "fast"
    llm = FakeLLM(settings)
    report = tmp_path / "fast.md"
    res = pipeline.run([DOC], report, settings, llm=llm)
    assert not any(t.startswith(("EXPERT", "CRITIC", "CASES", "QUESTIONS")) for t in llm.tasks)
    assert res.questions  # вопросы собраны из замечаний без отдельного запроса


def test_document_set_is_checked_across_files(tmp_path, settings):
    a = tmp_path / "tz.md"
    b = tmp_path / "budget.csv"
    a.write_text("# Проект\n\nФ-1. Система должна отправлять отчёт сразу после закрытия месяца.\n\nБюджет проекта: 12 500 000 ₸.\n",
                 encoding="utf-8")
    b.write_text("Статья;Сумма\nРазработка;9 000 000\nТестирование;3 000 000\nИтого;12 000 000\n", encoding="utf-8")
    res, report = _run(tmp_path, settings, inputs=[a, b])
    assert res.doc.multi and "Комплект" in res.doc.name
    cross = [d for d in res.active if any("budget.csv" in x.loc for x in d.anchors)]
    assert cross, "должен быть дефект с местом во втором файле"
    assert "Файлы комплекта" in report.read_text(encoding="utf-8")


def test_cli_exit_codes(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("LLM_PROVIDER", "local")
    monkeypatch.setenv("REQCHECK_LOCAL_ENGINE", str(ROOT / "tests" / "fake_engine.py"))
    out = tmp_path / "r.md"
    assert main([str(DOC), str(out), "--no-color"]) == 0
    assert out.is_file() and "ИТОГ" in capsys.readouterr().out
    assert main([str(tmp_path / "missing.md"), str(out)]) == 2
    assert main([str(DOC)]) == 2
    assert main(["--check-llm"]) == 0
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assert main([str(DOC), str(out)]) == 3
