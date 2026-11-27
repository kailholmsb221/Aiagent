"""Вид отчёта: Markdown для человека и JSON с теми же данными. Формат меняется только здесь."""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from .checker import QUALITY_RU, VERDICT_TEXT, Defect, Stats, sort_defects
from .criteria import ALL, INDIVIDUAL, SET, SET_TO_INDIVIDUAL, SEVERITY_ICON, SEVERITY_RANK, SEVERITY_RU
from .document import Document
from .segmenter import KIND_RU, Requirement
from .team import PRIORITY_RU, Question

VERDICT_ICON = {"no": "🔴", "conditional": "🟠", "yes": "🟢"}


@dataclass
class Result:
    doc: Document
    passport: dict
    requirements: list[Requirement]
    defects: list[Defect]  # все, включая отклонённые критиком
    questions: list[Question]
    cases: list[dict]
    verdict: str
    quality: str
    stats: Stats
    seg_notes: list[str] = field(default_factory=list)
    clarify: dict | None = None
    trace_dir: str = ""

    @property
    def active(self) -> list[Defect]:
        return [d for d in self.defects if d.critic != "reject"]

    @property
    def rejected(self) -> list[Defect]:
        return [d for d in self.defects if d.critic == "reject"]


def _cell(text: str) -> str:
    return " ".join(str(text or "").replace("|", "\\|").split())


def _crit_name(key: str) -> str:
    return ALL[key].name if key in ALL else key


def _req_label(r: Requirement) -> str:
    return f"{r.rid} ({r.doc_id})" if r.doc_id else r.rid


def _card(d: Defect, reqs: dict[str, Requirement]) -> list[str]:
    who = ", ".join(d.req_ids) if d.req_ids else "набор требований"
    head = f"**{SEVERITY_ICON[d.severity]} {d.did} · {_crit_name(d.criterion)} · {who}**"
    if len(d.sources) > 1:
        head += f" — подтвердили {len(d.sources)} проверки"
    out = [head, ""]
    for a in d.anchors:
        mark = "" if a.verified else " ⚠ точная цитата не найдена, привязано к требованию"
        out.append(f"> «{a.quote}» — {a.loc}{mark}")
    out.append("")
    out.append(f"- **Проблема.** {d.problem}")
    if d.fix:
        out.append(f"- **Как исправить.** {d.fix}")
    if d.question:
        out.append(f"- **Вопрос автору.** {d.question}")
    tail = f"Источник: {' + '.join(d.sources)}"
    if d.critic:
        word = {"confirm": "подтвердил", "downgrade": "понизил серьёзность", "upgrade": "повысил серьёзность"}.get(d.critic, d.critic)
        tail += f" · Критик: {word}" + (f" ({d.critic_reason})" if d.critic_reason and d.critic != "confirm" else "")
    out.append(f"- {tail}")
    out.append("")
    return out


def _reason(res: Result) -> str:
    a = res.active
    crit = [d for d in a if d.severity == "critical"]
    major = [d for d in a if d.severity == "major"]
    if res.verdict == "no":
        kinds = Counter(_crit_name(d.criterion) for d in crit).most_common(3)
        return (f"Найдено критичных дефектов: {len(crit)} ({', '.join(f'{k.lower()} — {n}' for k, n in kinds)}). "
                "Пока они не исправлены, разработка и тестирование получат разные ожидания от системы.")
    if res.verdict == "conditional":
        return (f"Критичных дефектов нет, но есть существенные: {len(major)}. Работу можно начинать по частям "
                "документа, которых они не касаются; сами замечания нужно закрыть до реализации затронутых требований.")
    return "Критичных и существенных дефектов не найдено. Оставшиеся замечания касаются оформления и не мешают работе."


def render_markdown(res: Result) -> str:
    a = sort_defects(res.active)
    reqs = {r.rid: r for r in res.requirements}
    counts = {s: sum(d.severity == s for d in a) for s in SEVERITY_RANK}
    blocking = [q for q in res.questions if q.priority == "blocking"]
    L: list[str] = []
    L.append(f"# Отчёт о проверке требований: {res.doc.name}")
    L.append("")
    L.append(f"> **Итог: {VERDICT_ICON[res.verdict]} {VERDICT_TEXT[res.verdict]}.**  ")
    L.append(f"> Требований: {len(res.requirements)} · Дефектов: 🔴 {counts['critical']} · 🟠 {counts['major']} · "
             f"🟡 {counts['minor']} · Вопросов к автору ТЗ: {len(res.questions)} (блокирующих: {len(blocking)}) · "
             f"Качество документа: {QUALITY_RU[res.quality]}")
    L.append("")
    L.append("Обозначения: 🔴 критично — блокирует разработку или тест · 🟠 существенно — исправить до начала работ · "
             "🟡 незначительно — оформление. Каждое замечание привязано к месту в документе; место определяет код агента, а не модель.")
    L.append("")

    # 1. Паспорт
    L += ["## 1. Паспорт прогона", "", "| Параметр | Значение |", "| --- | --- |"]
    for k, v in res.passport.items():
        L.append(f"| {k} | {_cell(v)} |")
    L.append("")

    # 2. Нарезка
    L += ["## 2. Как агент нарезал требования", "",
          "| ID в отчёте | ID в документе | Тип | Где | Краткая формулировка | Начало цитаты |",
          "| --- | --- | --- | --- | --- | --- |"]
    for r in res.requirements:
        L.append(f"| {r.rid} | {r.doc_id or '—'} | {KIND_RU.get(r.kind, r.kind)} | {_cell(r.loc)} | "
                 f"{_cell(r.summary)} | «{_cell(r.quote[:90])}{'…' if len(r.quote) > 90 else ''}» |")
    L.append("")
    without_id = sum(1 for r in res.requirements if not r.doc_id)
    if without_id:
        L.append(f"У {without_id} из {len(res.requirements)} требований в документе нет собственного идентификатора — "
                 "агент присвоил свой (R-…) и сохранил цитату.")
        L.append("")
    for n in res.seg_notes:
        L.append(f"- {n}")
    if res.seg_notes:
        L.append("")

    # 3. Каждое требование
    L += ["## 3. Проверка каждого требования", "",
          "Каждое требование проверено по девяти свойствам ISO/IEC/IEEE 29148 п. 5.2.5. "
          "✓ — нарушений не найдено; значок серьёзности — найдено нарушение этого свойства.", ""]
    L.append("| Требование | " + " | ".join(c.short for c in INDIVIDUAL) + " | Дефекты |")
    L.append("| --- |" + " :-: |" * len(INDIVIDUAL) + " --- |")
    per_req: dict[str, list[Defect]] = {r.rid: [] for r in res.requirements}
    for d in a:
        for rid in d.req_ids:
            if rid in per_req:
                per_req[rid].append(d)
    for r in res.requirements:
        cells = []
        for c in INDIVIDUAL:
            worst = None
            for d in per_req[r.rid]:
                key = d.criterion if d.criterion in {x.key for x in INDIVIDUAL} else SET_TO_INDIVIDUAL.get(d.criterion)
                if key == c.key and (worst is None or SEVERITY_RANK[d.severity] < SEVERITY_RANK[worst]):
                    worst = d.severity
            cells.append(SEVERITY_ICON[worst] if worst else "✓")
        ids = ", ".join(d.did for d in per_req[r.rid]) or "—"
        L.append(f"| {_req_label(r)} | " + " | ".join(cells) + f" | {ids} |")
    L.append("")
    L.append("Свойства: " + "; ".join(f"**{c.short}** — {c.name.lower()}" for c in INDIVIDUAL) + ".")
    L.append("")
    shown: set[str] = set()
    req_scope = [d for d in a if d.scope == "requirement" and d.req_ids]
    if req_scope:
        L += ["### Замечания к требованиям", ""]
        for r in res.requirements:
            mine = [d for d in req_scope if d.req_ids[0] == r.rid]
            if not mine:
                continue
            L.append(f"#### {_req_label(r)} — {r.summary} · {r.loc}")
            L.append("")
            for d in mine:
                L += _card(d, reqs)
                shown.add(d.did)
    else:
        L += ["Замечаний к отдельным требованиям нет.", ""]

    # 4. Набор
    L += ["## 4. Проверка всего набора требований", "",
          "Набор проверен по свойствам ISO/IEC/IEEE 29148 п. 5.2.6 и IEEE 830 п. 4.3.", "",
          "| Свойство набора | Стандарт | Результат | Дефекты |", "| --- | --- | --- | --- |"]
    for c in SET:
        mine = [d for d in a if d.criterion == c.key or (d.scope == "set" and SET_TO_INDIVIDUAL.get(c.key) == d.criterion)]
        if mine:
            worst = min(mine, key=lambda d: SEVERITY_RANK[d.severity]).severity
            res_text = f"{SEVERITY_ICON[worst]} нарушений: {len(mine)}"
            ids = ", ".join(d.did for d in mine)
        else:
            res_text, ids = "✓ нарушений не найдено", "—"
        L.append(f"| {c.name} | {c.standard} | {res_text} | {ids} |")
    L.append("")
    set_scope = [d for d in a if d.did not in shown]
    if set_scope:
        L += ["### Замечания к набору в целом", ""]
        for d in set_scope:
            L += _card(d, reqs)
    else:
        L += ["Отдельных замечаний к набору нет: все найденные дефекты относятся к конкретным требованиям (раздел 3).", ""]

    # 5. Сводка
    with_defects = sum(1 for r in res.requirements if per_req[r.rid])
    kinds = Counter(KIND_RU.get(r.kind, r.kind) for r in res.requirements)
    L += ["## 5. Сводка", "",
          f"- Требований: **{len(res.requirements)}** ({', '.join(f'{k} — {n}' for k, n in kinds.most_common())}).",
          f"- Требований с нарушениями: **{with_defects}** из {len(res.requirements)}.",
          f"- Нарушений: **{len(a)}** — 🔴 критичных {counts['critical']}, 🟠 существенных {counts['major']}, "
          f"🟡 незначительных {counts['minor']}.",
          f"- Уточняющих вопросов к автору ТЗ: **{len(res.questions)}**, из них блокирующих {len(blocking)}."]
    if res.rejected:
        L.append(f"- Отклонено критиком как ложные срабатывания: {len(res.rejected)} (приложение А).")
    if res.stats.dropped_unanchored:
        L.append(f"- Отброшено замечаний модели, которые не удалось привязать к тексту документа: {res.stats.dropped_unanchored}.")
    for step in res.stats.failed_steps:
        L.append(f"- ⚠ {step}")
    L.append("")
    by_crit = Counter(d.criterion for d in a)
    if by_crit:
        L += ["| Нарушенное свойство | 🔴 | 🟠 | 🟡 | Всего |", "| --- | :-: | :-: | :-: | :-: |"]
        for key, total in by_crit.most_common():
            row = [sum(1 for d in a if d.criterion == key and d.severity == s) for s in SEVERITY_RANK]
            L.append(f"| {_crit_name(key)} | {row[0] or ''} | {row[1] or ''} | {row[2] or ''} | {total} |")
        L.append("")
    crit = [d for d in a if d.severity == "critical"]
    L.append("### Критичные дефекты")
    L.append("")
    if crit:
        for d in crit:
            L.append(f"- 🔴 **{d.did}** ({_crit_name(d.criterion).lower()}, {d.anchors[0].loc}): {d.problem}")
    else:
        L.append("Критичных дефектов (непроверяемых, противоречивых, неполных формулировок) не найдено.")
    L.append("")

    # 6. Итог
    L += ["## 6. Итог: можно ли начинать разработку и тестирование", "",
          f"**{VERDICT_ICON[res.verdict]} {VERDICT_TEXT[res.verdict]}.** {_reason(res)}", ""]
    first = [d for d in a if d.severity in ("critical", "major")][:7]
    if first:
        L += ["### Что исправить в первую очередь", ""]
        for i, d in enumerate(first, 1):
            fix = d.fix or d.problem
            L.append(f"{i}. {SEVERITY_ICON[d.severity]} **{d.did}**, {d.anchors[0].loc}. {fix}")
        L.append("")
    if blocking:
        L += ["### Что уточнить у автора в первую очередь", ""]
        for i, q in enumerate(blocking[:5], 1):
            L.append(f"{i}. **{q.qid}.** {q.text}")
        L.append("")

    # 7. Вопросы
    L += ["## 7. Уточняющие вопросы к автору ТЗ", ""]
    if res.questions:
        L.append("Без ответов на блокирующие вопросы требования нельзя однозначно реализовать и протестировать. "
                 "Варианты ответа предложены по контексту документа, первый — наиболее вероятный.")
        L.append("")
        for q in res.questions:
            L.append(f"**{q.qid} · {PRIORITY_RU.get(q.priority, q.priority)} · кому: {q.role}**")
            L.append("")
            L.append(q.text)
            L.append("")
            if q.options:
                L.append("- Варианты ответа: " + " / ".join(f"{chr(0x430 + i)}) {o}" for i, o in enumerate(q.options)))
            if q.why:
                L.append(f"- Почему важно: {q.why}")
            if q.anchor:
                L.append(f"- Место: «{q.anchor.quote}» — {q.anchor.loc}")
            if q.defect_ids:
                L.append(f"- Связанные дефекты: {', '.join(q.defect_ids)}")
            if q.answer:
                L.append(f"- **Ответ автора:** {q.answer}")
            L.append("")
    else:
        L += ["Вопросов нет: документ не содержит развилок, которые нельзя закрыть без автора.", ""]

    n = 8
    if res.clarify is not None:
        L += [f"## {n}. Протокол уточнений: формулировки по ответам автора", ""]
        if res.clarify.get("revisions"):
            for r in res.clarify["revisions"]:
                L.append(f"- **Было** ({r['loc']}): «{r['old']}»  ")
                L.append(f"  **Стало:** {r['new']}" + (f"  \n  На основании: {', '.join(r['based_on'])}" if r["based_on"] else ""))
            L.append("")
        else:
            L += ["По полученным ответам формулировки не менялись.", ""]
        if res.clarify.get("still_open"):
            L += [f"Остались без ответа: {', '.join(res.clarify['still_open'])}.", ""]
        n += 1

    if res.cases:
        L += [f"## {n}. Черновик критериев приёмки", "",
              "Предложение тест-аналитика для требований без критериев приёмки и для мест с дефектами. "
              "Это черновик: значения нужно подтвердить у автора ТЗ.", "",
              "| Требование | Дано | Когда | Тогда | Примечание |", "| --- | --- | --- | --- | --- |"]
        for c in res.cases:
            L.append(f"| {c['req'] or '—'} | {_cell(c['given'])} | {_cell(c['when'])} | {_cell(c['then'])} | {_cell(c['note'])} |")
        L.append("")

    if res.rejected:
        L += ["## Приложение А. Замечания, отклонённые критиком", "",
              "Показаны, чтобы было видно, что и почему отброшено. В итог и сводку не входят.", ""]
        for d in res.rejected:
            L.append(f"- {SEVERITY_ICON[d.severity]} {d.did} ({_crit_name(d.criterion).lower()}, {d.anchors[0].loc}): "
                     f"{d.problem} — *отклонено: {d.critic_reason or 'ложное срабатывание'}*")
        L.append("")

    L += ["## Приложение Б. Журнал прогона", "",
          f"Все запросы к модели и её ответы сохранены в папке `{res.trace_dir}`. "
          "Журнал показывает, что отчёт сформирован агентом по выданному документу, а не написан вручную.", ""]
    return "\n".join(L)


def to_json(res: Result) -> dict:
    a = sort_defects(res.active)
    return {
        "passport": res.passport,
        "document": {"name": res.doc.name, "sources": res.doc.sources, "lines": len(res.doc.lines)},
        "verdict": res.verdict,
        "verdict_text": VERDICT_TEXT[res.verdict],
        "quality_class": res.quality,
        "summary": {
            "requirements": len(res.requirements),
            "defects": len(a),
            "critical": sum(d.severity == "critical" for d in a),
            "major": sum(d.severity == "major" for d in a),
            "minor": sum(d.severity == "minor" for d in a),
            "questions": len(res.questions),
            "blocking_questions": sum(q.priority == "blocking" for q in res.questions),
            "rejected_by_critic": len(res.rejected),
            "dropped_unanchored": res.stats.dropped_unanchored,
            "failed_steps": res.stats.failed_steps,
        },
        "requirements": [r.to_dict() for r in res.requirements],
        "defects": [d.to_dict() for d in a],
        "rejected": [d.to_dict() for d in res.rejected],
        "questions": [q.to_dict() for q in res.questions],
        "acceptance_cases": res.cases,
        "clarify": res.clarify,
    }


def write(res: Result, report_path: Path) -> Path:
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(render_markdown(res), encoding="utf-8")
    json_path = report_path.with_suffix(".json")
    json_path.write_text(json.dumps(to_json(res), ensure_ascii=False, indent=2), encoding="utf-8")
    return json_path


def terminal_summary(res: Result, report_path: Path, color: bool = True) -> str:
    """Короткий ответ в терминал: итог, критичные дефекты, главные вопросы."""
    def c(code: str, text: str) -> str:
        return f"\033[{code}m{text}\033[0m" if color else text

    a = sort_defects(res.active)
    counts = {s: sum(d.severity == s for d in a) for s in SEVERITY_RANK}
    tone = {"no": "1;31", "conditional": "1;33", "yes": "1;32"}[res.verdict]
    out = ["", c(tone, f"ИТОГ: {VERDICT_TEXT[res.verdict]}"),
           f"Требований: {len(res.requirements)} · дефектов: {c('31', str(counts['critical']) + ' критичных')}, "
           f"{c('33', str(counts['major']) + ' существенных')}, {counts['minor']} незначительных · "
           f"вопросов к автору: {len(res.questions)} · качество документа: {QUALITY_RU[res.quality]}", ""]
    top = [d for d in a if d.severity == "critical"][:6] or [d for d in a if d.severity == "major"][:6]
    for d in top:
        col = "31" if d.severity == "critical" else "33"
        out.append(c(col, f"{SEVERITY_RU[d.severity].upper()} {d.did}") + f" · {d.anchors[0].loc}")
        out.append(f"   «{d.anchors[0].quote[:140]}»")
        out.append(f"   {d.problem}")
    qs = [q for q in res.questions if q.priority == "blocking"][:4] or res.questions[:3]
    if qs:
        out += ["", c("1", "Главные вопросы к автору ТЗ:")]
        out += [f"   {q.qid}. {q.text}" for q in qs]
    if res.stats.failed_steps:
        out += ["", c("33", f"Внимание: часть шагов не выполнена ({len(res.stats.failed_steps)}), подробности в сводке отчёта.")]
    out += ["", f"Полный отчёт: {report_path}", f"Данные: {report_path.with_suffix('.json')}", ""]
    return "\n".join(out)
