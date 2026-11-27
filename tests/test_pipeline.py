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


def test_interviewer_cannot_hide_or_deprioritize_questions_for_critical_defects(tmp_path, settings):
    from reqcheck.checker import Defect, Stats
    from reqcheck.document import Document
    from reqcheck.team import build_questions

    doc = Document.load([DOC])
    a = doc.locate("Месяц определяется по дате совершения покупки в Алматы")
    b = doc.locate("Сервис передаёт push на отправку в течение минуты после получения события")
    defects = [
        Defect("D-001", "critical", "consistent", [a], "Даты расходятся.", "",
               question="Какое правило определяет расчётный месяц?"),
        Defect("D-002", "critical", "verifiable", [b], "Нет способа измерения.", "",
               question="Как измеряется срок отправки уведомления?"),
    ]

    class Partial(FakeLLM):
        def _questions(self, user, task):
            return {"questions": [{"text": defects[0].question, "priority": "nice",
                                   "quote": a.quote, "defect_ids": ["D-001"],
                                   "options": ["Дата операции", "Дата обработки"]}]}

    questions = build_questions(doc, defects, Partial(settings), Stats(), 120_000)
    assert len(questions) == 2
    assert {did for q in questions for did in q.defect_ids} == {"D-001", "D-002"}
    assert all(q.priority == "blocking" for q in questions)


def test_critic_final_severity_is_respected_even_with_confirm_label(settings):
    from reqcheck.checker import Defect, Stats
    from reqcheck.document import Document
    from reqcheck.team import run_critic

    doc = Document.load([DOC])
    anchor = doc.locate("Сервис передаёт push на отправку в течение минуты после получения события")
    defect = Defect("D-001", "critical", "verifiable", [anchor], "Описание проблемы.", "")

    class Critic(FakeLLM):
        def _critic(self, user, task):
            return {"reviews": [{"did": "D-001", "verdict": "confirm", "severity": "major"}]}

    run_critic(doc, [defect], Critic(settings), Stats(), 120_000)
    assert defect.severity == "major" and defect.critic == "downgrade"


@pytest.mark.parametrize("evidence_is_real", [False, True])
def test_critical_rejection_requires_verified_evidence_and_independent_confirmation(settings, evidence_is_real):
    from reqcheck.checker import Defect, Stats
    from reqcheck.document import Document
    from reqcheck.team import run_critic

    doc = Document.load([DOC])
    anchor = doc.locate("Месяц определяется по дате совершения покупки в Алматы")
    defect = Defect("D-001", "critical", "correct", [anchor], "Противоречие в правиле расчёта месяца.", "")

    class Critic(FakeLLM):
        def _critic(self, user, task):
            return {"reviews": [{"did": "D-001", "verdict": "reject",
                                 "evidence_quote": anchor.quote if evidence_is_real else FAKE_QUOTE}]}

        def _critic_verify(self, user, task):
            return {"reviews": [{"did": "D-001", "verdict": "confirm", "evidence_quote": ""}]}

    run_critic(doc, [defect], Critic(settings), Stats(), 120_000)
    assert defect.critic == "confirm" and defect.severity == "critical"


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


def test_expert_checks_marked_as_defect_become_findings(tmp_path, settings):
    """Эксперт ведёт протокол сверок; дефектом становится только запись с defect=true и настоящей цитатой."""
    class Protocol(FakeLLM):
        def _expert(self, user, task):
            if task != "EXPERT_OMISSIONS":
                return {"checks": []}
            return {"checks": [
                {"check": 1, "quote": "Когда расходы переходят от суммы ниже порога", "result": "сходится", "defect": False,
                 "problem": "Эта запись не дефект и в отчёт попасть не должна."},
                {"check": 1, "quote": "Когда расходы переходят от суммы ниже порога", "result": "не описано", "defect": True,
                 "criterion": "complete", "severity": "major", "fix": "Описать поведение.",
                 "problem": "Не описано поведение, если расходы уже выше порога в момент включения уведомления."},
                {"check": 3, "quote": FAKE_QUOTE, "result": "выдумано", "defect": "true",
                 "problem": "Запись с выдуманной цитатой должна быть отброшена."}]}

    report = tmp_path / "r.md"
    res = pipeline.run([DOC], report, settings, llm=Protocol(settings))
    found = [d for d in res.defects if "уже выше порога" in d.problem]
    assert len(found) == 1 and found[0].anchors[0].line_start == 39 and found[0].anchors[0].verified
    text = report.read_text(encoding="utf-8")
    assert "в отчёт попасть не должна" not in text and FAKE_QUOTE not in text


def test_severity_scale_is_enforced_by_code_and_distinct_defects_are_not_merged(tmp_path, settings):
    """Модель не может объявить критичным то, что по шкале критичным не бывает, а слияние дублей не глотает
    разные дефекты, у которых совпала одна вспомогательная строка."""
    class Loud(FakeLLM):
        def _expert(self, user, task):
            if task == "EXPERT_API":
                return {"checks": [
                    {"check": 1, "defect": True, "criterion": "consistent", "severity": "critical",
                     "quote": "| **REST type** | GET |", "problem": "Сохранение данных описано через HTTP GET вместо POST."},
                    {"check": 3, "defect": True, "criterion": "consistent", "severity": "minor",
                     "quote": "| `amount` | string | При успехе | Порог в тенге | `limit_kzt` |",
                     "related_quote": "| `amount` | integer | 32 bit | Да | 1 000–1 000 000 | Порог в тенге | `limit_kzt` |",
                     "problem": "Тип поля amount в запросе integer, а в ответе string."}]}
            if task == "EXPERT_TERMS":
                return {"checks": [
                    {"check": 2, "defect": True, "criterion": "consistent", "severity": "major",
                     "quote": "сумму покупки в тиынах, признак отправки и порог в тенге",
                     "related_quote": "| `amount` | integer | 32 bit | Да | 1 000–1 000 000 | Порог в тенге | `limit_kzt` |",
                     "problem": "Сумма покупки хранится в тиынах, а порог в тенге: без пересчёта сравнение ошибётся в 100 раз."}]}
            return {"checks": []}

    res = pipeline.run([DOC], tmp_path / "r.md", settings, llm=Loud(settings))
    get = [d for d in res.defects if "HTTP GET" in d.problem]
    assert get and all(d.severity == "major" for d in get)  # appropriate выше major не поднимается
    kinds = {("тиынах" in d.problem, "integer" in d.problem) for d in res.defects}
    assert (True, False) in kinds and (False, True) in kinds  # единицы и тип поля остались двумя дефектами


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
