"""Весь прогон в одной функции run(). Код читать начинайте отсюда.

    1. прочитать файл(ы) и пронумеровать строки          loader.py, document.py     0 запросов
    2. нарезать на требования R-01, R-02…                 segmenter.py               1
    3. правила-регулярки                                  rules.py                   0
    4. каждое требование по 9 свойствам (пакетами)         checker.check_individual   ~N/6
    5. набор целиком по 8 свойствам                        checker.check_set          1
    6. эксперты: противоречия, пропуски, API, термины, НФТ team.run_experts           5 (+1 для комплекта)
    7. слить дубли, критик отсеивает ложные дефекты        team.merge_duplicates, run_critic  1
    8. уточняющие вопросы к автору ТЗ                      team.build_questions       1
    9. черновик критериев приёмки                          team.run_cases             1
   10. итог и запись отчёта                                checker.decide, report.py  0
"""

from __future__ import annotations

import datetime as _dt
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable

from . import __version__, prompts, report
from .checker import Stats, check_individual, check_set, decide, quality_class, rule_defects, sort_defects
from .config import ROOT, Settings
from .document import Document
from .llm import BaseLLM, LLMError, LLMFatal, Trace, log, make_llm
from .rules import apply_rules
from .segmenter import fallback_segment, segment
from .team import build_questions, merge_duplicates, number, run_cases, run_clarify, run_critic, run_experts


def agent_version() -> str:
    try:
        commit = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--short", "HEAD"], capture_output=True,
                                text=True, timeout=5).stdout.strip()
        dirty = subprocess.run(["git", "-C", str(ROOT), "status", "--porcelain", "--untracked-files=no"],
                               capture_output=True, text=True, timeout=5).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        commit, dirty = "", ""
    if commit:
        return f"reqcheck {__version__}, коммит {commit}" + (" + незакоммиченные правки" if dirty else "")
    return f"reqcheck {__version__}"


def trace_dir_for(report_path: Path) -> Path:
    return report_path.with_name(report_path.stem + ".trace")


def check_llm(settings: Settings) -> str:
    """Быстрая проверка связи с моделью: один короткий запрос."""
    llm = make_llm(settings)
    data = llm.ask_json("ping", prompts.SYSTEM, prompts.PING)
    if data.get("ok") is not True:
        raise LLMError(f"модель ответила не по схеме: {data}")
    return llm.label


def run(inputs: list[Path], report_path: Path, settings: Settings, *,
        llm: BaseLLM | None = None, ask: Callable[[report.Result], None] | None = None) -> report.Result:
    """Проверяет документ (или комплект документов) и пишет отчёт. Возвращает Result.

    ask — необязательный диалог с автором ТЗ: получает Result, заполняет question.answer.
    """
    t0 = time.time()
    stats = Stats()
    full = settings.mode != "fast"
    limit = settings.max_doc_chars

    log("[1/10] Читаю документ…")
    doc = Document.load(inputs)
    trace = Trace(trace_dir_for(report_path))
    if llm is None:
        llm = make_llm(settings, trace)
    else:
        llm.trace = trace
    log(f"        строк: {len(doc.lines)}, модель: {llm.label}")

    log("[2/10] Нарезаю на требования…")
    reqs, seg_notes = segment(doc, llm)
    if not reqs:
        reqs = fallback_segment(doc)
        if reqs:
            seg_notes.append("Модель не выделила требования; использованы строки с явными идентификаторами.")
    if not reqs:
        raise LLMError("не удалось выделить ни одного требования: проверьте, что на вход подан документ с требованиями")
    log(f"        требований: {len(reqs)}")

    log("[3/10] Применяю правила-регулярки…")
    req_lines = {n for r in reqs for n in range(r.line_start, r.line_end + 1)}
    defects = rule_defects(doc, apply_rules(doc, req_lines), reqs)

    log(f"[4/10] Проверяю каждое требование по 9 свойствам ({-(-len(reqs) // settings.batch_size)} пакетов)…")
    defects += check_individual(doc, reqs, llm, stats, settings.batch_size, settings.concurrency, limit)

    if full:
        log("[5/10] Проверяю набор целиком и [6/10] запускаю экспертов…")
        with ThreadPoolExecutor(max_workers=2) as pool:
            f_set = pool.submit(check_set, doc, reqs, llm, stats, limit)
            f_exp = pool.submit(run_experts, doc, reqs, llm, stats, settings.concurrency, limit)
            defects += f_set.result()
            defects += f_exp.result()
    else:
        log("[5/10] Проверяю набор целиком…")
        defects += check_set(doc, reqs, llm, stats, limit)

    log("[7/10] Сливаю дубли" + (" и отдаю критику…" if full else "…"))
    defects = sort_defects(merge_duplicates(defects))
    number(defects)
    if full:
        run_critic(doc, defects, llm, stats, limit)
        defects = sort_defects(defects)
        number(defects)

    log("[8/10] Готовлю уточняющие вопросы к автору ТЗ…")
    questions = build_questions(doc, defects, llm if full else None, stats, limit)

    cases: list[dict] = []
    if full:
        log("[9/10] Готовлю черновик критериев приёмки…")
        cases = run_cases(doc, reqs, defects, llm, stats, limit)

    verdict = decide(defects)
    quality = quality_class(defects)

    result = report.Result(doc, {}, reqs, defects, questions, cases, verdict, quality, stats, seg_notes,
                           trace_dir=trace_dir_for(report_path).name)

    if ask is not None and questions:
        ask(result)
        if any(q.answer.strip() for q in questions):
            log("        Переписываю формулировки по ответам автора…")
            result.clarify = run_clarify(doc, questions, llm, stats, limit)

    elapsed = int(time.time() - t0)
    result.passport = {
        "Документ": doc.name,
        "Дата прогона": _dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "Модель": llm.label,
        "Версия агента": agent_version(),
        "Режим": "полный (эксперты, критик, вопросы, критерии приёмки)" if full else "быстрый (без экспертов и критика)",
        "Запросов к LLM": f"{llm.requests}" + (f" (ещё {llm.cache_hits} из кэша)" if llm.cache_hits else ""),
        "Длительность": f"{elapsed // 60} мин {elapsed % 60} с",
        "Критерии": "ISO/IEC/IEEE 29148:2018 п. 5.2.5 и 5.2.6; IEEE 830-1998 п. 4.3",
    }
    if doc.multi:
        result.passport["Файлы комплекта"] = ", ".join(doc.sources)

    log("[10/10] Пишу отчёт…")
    report.write(result, report_path)
    return result


__all__ = ["run", "check_llm", "agent_version", "LLMError", "LLMFatal"]
