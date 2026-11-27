"""«Команда» ревью: эксперты, слияние дублей, критик, интервьюер (уточняющие вопросы), тест-аналитик."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from difflib import SequenceMatcher

from . import prompts
from .checker import Defect, Stats, _clean, _doc_context, build_defect, req_list
from .criteria import ALL, SEVERITY_ICON, SEVERITY_RANK, cap_severity, norm_severity
from .document import Anchor, Document, normalize
from .llm import BaseLLM, LLMError, LLMFatal, as_list, log
from .segmenter import Requirement

EXPERTS = ["contradictions", "omissions", "api", "terms", "nfr"]

# свойства, которые описывают одну и ту же проблему разными словами
_GROUPS = [
    {"unambiguous", "verifiable", "comprehensible"},
    {"complete", "complete_set", "validatable"},
    {"consistent", "correct"},
    {"appropriate", "feasible", "feasible_set"},
    {"conforming", "traceable", "ranked", "modifiable", "necessary", "singular"},
]


def _group(criterion: str) -> int:
    for i, g in enumerate(_GROUPS):
        if criterion in g:
            return i
    return -1


def _is_true(value) -> bool:
    return value is True or str(value).strip().lower() in ("true", "1", "да", "yes")


# --- эксперты ----------------------------------------------------------------
def run_experts(doc: Document, reqs: list[Requirement], llm: BaseLLM, stats: Stats,
                workers: int, doc_limit: int) -> list[Defect]:
    keys = list(EXPERTS) + (["crossdoc"] if doc.multi else [])
    context = _doc_context(doc, doc_limit)

    def run_one(key: str) -> tuple[str, list[dict]]:
        title = prompts.EXPERT_TITLES[key]
        try:
            data = llm.ask_json(f"expert_{key}", prompts.SYSTEM, prompts.EXPERT % {
                "key": key.upper(), "title": title, "focus": prompts.EXPERT_FOCUS[key], "doc": context})
            found = [x for x in as_list(data.get("findings")) if isinstance(x, dict)]
            # Эксперт ведёт протокол сверок и сам помечает, где нашёл дефект. Отдельного списка «итоговых»
            # находок нет: слабые модели записывали расхождение в протокол и забывали перенести его в итог.
            found += [x for x in as_list(data.get("checks")) if isinstance(x, dict) and _is_true(x.get("defect"))]
            return key, found
        except LLMFatal:
            raise
        except LLMError as e:
            stats.failed_steps.append(f"{title.capitalize()} не отработал: {e}")
            log(f"  ! {title}: {e}")
            return key, []

    out: list[Defect] = []
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        for key, findings in pool.map(run_one, keys):
            title = prompts.EXPERT_TITLES[key].capitalize()
            for f in findings:
                f.pop("rid", None)
                d = build_defect(doc, f, title, reqs, stats, "requirement", "consistent")
                if d is not None:
                    out.append(d)
    return out


# --- слияние дублей ----------------------------------------------------------
def _overlap(a: Defect, b: Defect) -> bool:
    """Замечания указывают на одно и то же место.

    Одной общей строки мало: противоречие «тип поля в запросе и ответе» и противоречие «единицы в данных и в API»
    оба ссылаются на строку параметра запроса, но это разные дефекты, и сливать их нельзя. Поэтому требуется,
    чтобы главная цитата каждого замечания лежала среди мест другого, либо чтобы главные цитаты стояли рядом
    (соседние строки одной таблицы) и хотя бы одна из них была среди мест другого замечания.
    """
    def hit(x, others) -> bool:
        return any(x.line_start <= y.line_end and y.line_start <= x.line_end for y in others)

    if not a.anchors or not b.anchors:
        return False
    pa, pb = a.anchors[0], b.anchors[0]
    a_in_b, b_in_a = hit(pa, b.anchors), hit(pb, a.anchors)
    near = abs(pa.line_start - pb.line_start) <= 2
    return (a_in_b and b_in_a) or (near and (a_in_b or b_in_a))


def _similar(a: str, b: str) -> float:
    return SequenceMatcher(None, normalize(a)[:400], normalize(b)[:400]).ratio()


def merge_duplicates(defects: list[Defect]) -> list[Defect]:
    """Одна проблема, найденная несколькими проверками, становится одним дефектом с пометкой о подтверждениях."""
    order = sorted(defects, key=lambda d: (SEVERITY_RANK.get(d.severity, 9), not d.verified, d.first_line))
    merged: list[Defect] = []
    for d in order:
        target = None
        for m in merged:
            if not _overlap(m, d):
                continue
            same_kind = m.criterion == d.criterion or (_group(m.criterion) == _group(d.criterion) != -1)
            shared = sum(any(x.line_start <= y.line_end and y.line_start <= x.line_end for y in d.anchors)
                         for x in m.anchors)
            # Одна строка может содержать несколько независимых проблем.
            if (same_kind and shared >= 2) or _similar(m.problem, d.problem) >= 0.5:
                target = m
                break
        if target is None:
            merged.append(d)
            continue
        for s in d.sources:
            if s not in target.sources:
                target.sources.append(s)
        for a in d.anchors:
            if a.verified and not any(a.line_start <= x.line_end and x.line_start <= a.line_end for x in target.anchors):
                target.anchors.append(a)
        if not target.question and d.question:
            target.question = d.question
        if not target.fix and d.fix:
            target.fix = d.fix
        for rid in d.req_ids:
            if rid not in target.req_ids:
                target.req_ids.append(rid)
        if target.scope == "set" and d.scope == "requirement" and d.req_ids:
            target.scope = "requirement"
    return merged


def number(defects: list[Defect]) -> None:
    for i, d in enumerate(defects, 1):
        d.did = f"D-{i:03d}"


# --- критик --------------------------------------------------------------------
def _defect_lines(defects: list[Defect]) -> str:
    rows = []
    for d in defects:
        quotes = " // ".join(f"«{a.quote}» ({a.loc})" for a in d.anchors[:2])
        rows.append(f"{d.did} [{d.severity}, {ALL[d.criterion].name if d.criterion in ALL else d.criterion}] "
                    f"{quotes}\n   Проблема: {d.problem}")
    return "\n".join(rows)


def run_critic(doc: Document, defects: list[Defect], llm: BaseLLM, stats: Stats, doc_limit: int) -> None:
    """Критик перечитывает серьёзные замечания и отклоняет ложные. Без критика дефекты остаются как есть."""
    serious = [d for d in defects if d.severity in ("critical", "major")]
    if not serious:
        return
    by_id = {d.did: d for d in serious}
    for start in range(0, len(serious), 40):
        part = serious[start:start + 40]
        try:
            data = llm.ask_json("critic", prompts.SYSTEM, prompts.CRITIC % {
                "defects": _defect_lines(part), "doc": _doc_context(doc, doc_limit)})
        except LLMFatal:
            raise
        except LLMError as e:
            stats.failed_steps.append(f"Критик не отработал, замечания оставлены без перепроверки: {e}")
            log(f"  ! критик: {e}")
            return
        reviews = [r for r in as_list(data.get("reviews")) if isinstance(r, dict)]
        disputed = [by_id[str(r.get("did") or "").strip()] for r in reviews
                    if str(r.get("did") or "").strip() in by_id
                    and by_id[str(r.get("did") or "").strip()].severity == "critical"
                    and str(r.get("verdict") or "").strip().lower() == "reject"]
        verified_rejections = set()
        if disputed:
            try:
                second = llm.ask_json("critic_verify", prompts.SYSTEM, prompts.CRITIC_VERIFY % {
                    "defects": _defect_lines(disputed), "doc": _doc_context(doc, doc_limit)})
                verified_rejections = {str(r.get("did") or "").strip()
                                       for r in as_list(second.get("reviews")) if isinstance(r, dict)
                                       and str(r.get("verdict") or "").strip().lower() == "reject"
                                       and doc.locate(str(r.get("evidence_quote") or "")) is not None}
            except LLMFatal:
                raise
            except LLMError as e:
                stats.failed_steps.append(f"Повторная проверка отклонений не выполнена; критичные замечания сохранены: {e}")
        for r in reviews:
            if not isinstance(r, dict):
                continue
            d = by_id.get(str(r.get("did") or "").strip())
            if d is None:
                continue
            verdict = str(r.get("verdict") or "").strip().lower()
            if verdict not in ("confirm", "reject", "downgrade", "upgrade"):
                continue
            if verdict == "reject" and d.severity == "critical" and d.did not in verified_rejections:
                d.critic = "confirm"
                d.critic_reason = "Отклонение критичного замечания не подтверждено независимой перепроверкой."
                continue
            if verdict == "reject" and doc.locate(str(r.get("evidence_quote") or "")) is None:
                # Критик тоже обязан опираться на документ. Общего утверждения
                # «это уже определено» недостаточно, чтобы удалить находку.
                d.critic = "confirm"
                d.critic_reason = "Отклонение не принято: критик не привёл проверяемую цитату из документа."
                continue
            d.critic = verdict
            d.critic_reason = _clean(r.get("reason"), 300)
            if verdict in ("confirm", "downgrade", "upgrade"):
                new = cap_severity(d.criterion, norm_severity(str(r.get("severity") or ""), d.severity))
                worse = SEVERITY_RANK[new] < SEVERITY_RANK[d.severity]
                if new != d.severity and (verdict == "confirm" or (verdict == "upgrade") == worse):
                    d.severity = new
                    d.critic = "upgrade" if worse else "downgrade"
                else:
                    d.critic = "confirm"


# --- уточняющие вопросы ----------------------------------------------------------
PRIORITY_RANK = {"blocking": 0, "important": 1, "nice": 2}
PRIORITY_RU = {"blocking": "блокирующий", "important": "важный", "nice": "желательный"}
_PRIORITY_ALIASES = {"блокирующий": "blocking", "важный": "important", "желательный": "nice",
                     "critical": "blocking", "major": "important", "minor": "nice",
                     "high": "blocking", "medium": "important", "low": "nice"}


@dataclass
class Question:
    qid: str
    text: str
    why: str
    options: list[str]
    role: str
    priority: str
    anchor: Anchor | None
    defect_ids: list[str] = field(default_factory=list)
    answer: str = ""

    def to_dict(self) -> dict:
        return {"qid": self.qid, "text": self.text, "why": self.why, "options": self.options, "role": self.role,
                "priority": self.priority, "anchor": self.anchor.to_dict() if self.anchor else None,
                "defect_ids": self.defect_ids, "answer": self.answer}


def _from_defects(defects: list[Defect]) -> list[Question]:
    """Запасной вариант без отдельного запроса: вопросы, которые проверяющие приложили к дефектам."""
    out: list[Question] = []
    for d in defects:
        if not d.question or d.critic == "reject":
            continue
        prio = {"critical": "blocking", "major": "important"}.get(d.severity, "nice")
        out.append(Question("", d.question, d.problem, [], "аналитик", prio, d.anchors[0] if d.anchors else None, [d.did]))
    return out


def build_questions(doc: Document, defects: list[Defect], llm: BaseLLM | None, stats: Stats,
                    doc_limit: int) -> list[Question]:
    active = [d for d in defects if d.critic != "reject"]
    by_id = {d.did: d for d in active}
    questions: list[Question] = []
    if llm is not None and active:
        rows = []
        for d in active[:60]:
            q = f"\n   Черновик вопроса: {d.question}" if d.question else ""
            first = d.anchors[0]
            rows.append(f"{d.did} [{d.severity}] «{first.quote}» ({first.loc})\n   Проблема: {d.problem}{q}")
        try:
            data = llm.ask_json("questions", prompts.SYSTEM, prompts.QUESTIONS % {
                "defects": "\n".join(rows), "doc": _doc_context(doc, doc_limit)})
            for x in as_list(data.get("questions")):
                if not isinstance(x, dict):
                    continue
                text = _clean(x.get("text"), 500)
                if len(text) < 8:
                    continue
                ids = [str(i).strip() for i in as_list(x.get("defect_ids")) if str(i).strip() in by_id]
                anchor = doc.locate(str(x.get("quote") or ""))
                if anchor is None and ids:
                    anchor = by_id[ids[0]].anchors[0]
                if anchor is None:  # вопрос без привязки к тексту в отчёт не попадает
                    stats.dropped_unanchored += 1
                    continue
                prio = str(x.get("priority") or "").strip().lower()
                prio = prio if prio in PRIORITY_RANK else _PRIORITY_ALIASES.get(prio, "important")
                if ids:
                    severity = min((by_id[did].severity for did in ids), key=SEVERITY_RANK.get)
                    prio = {"critical": "blocking", "major": "important", "minor": "nice"}[severity]
                options = [_clean(o, 200) for o in as_list(x.get("options")) if isinstance(o, (str, int, float)) and str(o).strip()][:4]
                questions.append(Question("", text, _clean(x.get("why"), 300), options,
                                          _clean(x.get("role"), 60) or "аналитик", prio, anchor, ids))
        except LLMFatal:
            raise
        except LLMError as e:
            stats.failed_steps.append(f"Интервьюер не отработал, вопросы собраны из замечаний: {e}")
            log(f"  ! вопросы: {e}")
    if not questions:
        questions = _from_defects(active)
    else:
        # Интервьюер может ответить только по части списка. Не теряем вопросы
        # по серьёзным дефектам, которые уже сформулировали проверяющие.
        covered = {did for q in questions for did in q.defect_ids}
        questions += _from_defects([d for d in active if d.did not in covered and d.severity != "minor"])
    # убираем повторы и упорядочиваем: сначала блокирующие
    uniq: list[Question] = []
    for q in questions:
        duplicate = next((u for u in uniq if _similar(q.text, u.text) >= 0.8), None)
        if duplicate is not None:
            duplicate.defect_ids = list(dict.fromkeys(duplicate.defect_ids + q.defect_ids))
            if PRIORITY_RANK[q.priority] < PRIORITY_RANK[duplicate.priority]:
                duplicate.priority = q.priority
            continue
        uniq.append(q)
    uniq.sort(key=lambda q: (PRIORITY_RANK.get(q.priority, 1), q.anchor.line_start if q.anchor else 0))
    uniq = uniq[:20]
    for i, q in enumerate(uniq, 1):
        q.qid = f"Q-{i:02d}"
    return uniq


# --- тест-аналитик -----------------------------------------------------------------
def run_cases(doc: Document, reqs: list[Requirement], defects: list[Defect], llm: BaseLLM, stats: Stats,
              doc_limit: int) -> list[dict]:
    known = {r.rid for r in reqs}
    active = [d for d in defects if d.critic != "reject" and d.severity != "minor"]
    rows = "\n".join(f"{d.did} [{d.severity}] {', '.join(d.req_ids) or 'набор'}: {d.problem}" for d in active[:40])
    try:
        data = llm.ask_json("cases", prompts.SYSTEM, prompts.CASES % {
            "reqs": req_list(reqs), "defects": rows or "нет", "doc": _doc_context(doc, doc_limit)})
    except LLMFatal:
        raise
    except LLMError as e:
        stats.failed_steps.append(f"Тест-аналитик не отработал: {e}")
        log(f"  ! критерии приёмки: {e}")
        return []
    out = []
    for c in as_list(data.get("cases")):
        if not isinstance(c, dict):
            continue
        case = {k: _clean(c.get(k), 300) for k in ("req", "given", "when", "then", "note")}
        if case["req"] not in known:
            case["req"] = ""
        if case["when"] and case["then"]:
            out.append(case)
    return out[:12]


# --- диалог с автором (интерактивный режим) -------------------------------------------
def run_clarify(doc: Document, questions: list[Question], llm: BaseLLM, stats: Stats, doc_limit: int) -> dict:
    answered = [q for q in questions if q.answer.strip()]
    if not answered:
        return {"revisions": [], "still_open": [q.qid for q in questions]}
    qa = "\n".join(f"{q.qid}. {q.text}\n   Место: «{q.anchor.quote if q.anchor else ''}»\n   Ответ автора: {q.answer}"
                   for q in answered)
    try:
        data = llm.ask_json("clarify", prompts.SYSTEM, prompts.CLARIFY % {"qa": qa, "doc": _doc_context(doc, doc_limit)})
    except LLMFatal:
        raise
    except LLMError as e:
        stats.failed_steps.append(f"Уточнение формулировок по ответам автора не выполнено: {e}")
        return {"revisions": [], "still_open": []}
    known = {q.qid for q in questions}
    revisions = []
    for r in as_list(data.get("revisions")):
        if not isinstance(r, dict):
            continue
        anchor = doc.locate(str(r.get("old_quote") or ""))
        new_text = _clean(r.get("new_text"), 800)
        if anchor is None or len(new_text) < 8:
            continue
        revisions.append({"old": anchor.quote, "loc": anchor.loc, "new": new_text,
                          "based_on": [str(i) for i in as_list(r.get("based_on")) if str(i) in known]})
    still = [str(i) for i in as_list(data.get("still_open")) if str(i) in known]
    still += [q.qid for q in questions if not q.answer.strip() and q.qid not in still]
    return {"revisions": revisions, "still_open": still}


def severity_line(defects: list[Defect]) -> str:
    active = [d for d in defects if d.critic != "reject"]
    return ", ".join(f"{SEVERITY_ICON[s]} {sum(d.severity == s for d in active)}" for s in ("critical", "major", "minor"))
