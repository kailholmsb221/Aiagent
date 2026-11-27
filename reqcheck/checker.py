"""Проверка требований и набора, сборка дефектов, итоговое решение."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from . import prompts
from .criteria import SEVERITY_RANK, SET_KEYS, cap_severity, norm_criterion, norm_severity
from .document import Anchor, Document, normalize
from .llm import BaseLLM, LLMError, LLMFatal, as_list, log
from .segmenter import Requirement
from .rules import classify_finding


@dataclass
class Defect:
    did: str
    severity: str
    criterion: str
    anchors: list[Anchor]
    problem: str
    fix: str
    question: str = ""
    req_ids: list[str] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)
    scope: str = "requirement"  # requirement | set
    critic: str = ""  # confirm | downgrade | upgrade | reject | ""
    critic_reason: str = ""

    @property
    def verified(self) -> bool:
        return bool(self.anchors) and all(a.verified for a in self.anchors)

    @property
    def first_line(self) -> int:
        return min((a.line_start for a in self.anchors), default=10 ** 9)

    def to_dict(self) -> dict:
        return {
            "did": self.did, "severity": self.severity, "criterion": self.criterion,
            "anchors": [a.to_dict() for a in self.anchors], "problem": self.problem, "fix": self.fix,
            "question": self.question, "req_ids": self.req_ids, "source": " + ".join(self.sources),
            "confirmations": len(self.sources), "scope": self.scope, "critic": self.critic,
            "critic_reason": self.critic_reason,
        }


@dataclass
class Stats:
    dropped_unanchored: int = 0  # замечания, которые не удалось привязать к тексту
    failed_steps: list[str] = field(default_factory=list)


def _clean(value, limit: int = 700) -> str:
    text = " ".join(str(value or "").split())
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + "…"


def reqs_for_lines(reqs: list[Requirement], anchors: list[Anchor]) -> list[str]:
    ids: list[str] = []
    for a in anchors:
        for r in reqs:
            if r.line_start <= a.line_end and a.line_start <= r.line_end and r.rid not in ids:
                ids.append(r.rid)
    return ids


def build_defect(doc: Document, f: dict, source: str, reqs: list[Requirement], stats: Stats,
                 scope: str = "requirement", default_criterion: str = "complete") -> Defect | None:
    """Превращает находку модели в дефект. Цитаты ищет код; без привязки к тексту дефект не создаётся."""
    by_rid = {r.rid: r for r in reqs}
    req = by_rid.get(str(f.get("rid") or "").strip())
    anchors: list[Anchor] = []
    main = doc.locate(str(f.get("quote") or ""), hint=req.line_start if req else None)
    if main is not None:
        anchors.append(main)
    related = str(f.get("related_quote") or "").strip()
    if related:
        second = doc.locate(related)
        if second is not None and (main is None or (second.line_start, second.line_end) != (main.line_start, main.line_end)):
            anchors.append(second)
    if main is None:
        if req is not None:
            # цитата не нашлась, но требование известно: привязываем к его строкам и помечаем ⚠
            anchors.insert(0, Anchor(req.quote, req.line_start, req.line_end, req.loc, False))
        elif not anchors:
            stats.dropped_unanchored += 1
            return None
    problem = _clean(f.get("problem"))
    if len(problem) < 10:
        stats.dropped_unanchored += 1
        return None
    criterion = norm_criterion(str(f.get("criterion") or ""), default_criterion)
    req_ids = [req.rid] if req else []
    for rid in reqs_for_lines(reqs, anchors):
        if rid not in req_ids:
            req_ids.append(rid)
    if scope == "requirement" and not req_ids:
        scope = "set"
    severity = cap_severity(criterion, norm_severity(str(f.get("severity") or "")))
    criterion, severity = classify_finding(criterion, severity, str(f.get("quote") or ""), problem)
    return Defect("", severity, criterion, anchors, problem,
                  _clean(f.get("fix")), _clean(f.get("question"), 400), req_ids, [source], scope)


def rule_defects(doc: Document, findings: list[dict], reqs: list[Requirement]) -> list[Defect]:
    out: list[Defect] = []
    for f in findings:
        anchors = []
        for i, n in enumerate(f["lines"]):
            text = f["quote"] if i == 0 else doc.lines[n - 1].text.strip()
            text = text.replace("**", "").replace("`", "").strip(" |*")
            anchors.append(Anchor(_clean(text, 320), n, n, doc.where(n, n, normalize(text)), True))
        req_ids = reqs_for_lines(reqs, anchors[:1])
        scope = "requirement" if req_ids and f["criterion"] not in SET_KEYS else "set"
        out.append(Defect("", f["severity"], f["criterion"], anchors, f["problem"], f["fix"], f.get("question", ""),
                          req_ids if scope == "requirement" else [], [f"Правило {f['rule']}"], scope))
    return out


# --- проверка каждого требования -------------------------------------------
def _req_block(doc: Document, batch: list[Requirement]) -> str:
    rows = []
    for r in batch:
        ident = f"{r.rid} ({r.doc_id})" if r.doc_id else r.rid
        span = f"строка {r.line_start}" if r.line_start == r.line_end else f"строки {r.line_start}–{r.line_end}"
        rows.append(f"{ident}, {span}, тип {r.kind}: {doc.text_of(r.line_start, r.line_end)}")
    return "\n".join(rows)


def _doc_context(doc: Document, limit: int) -> str:
    text = doc.numbered()
    if len(text) <= limit:
        return text
    return text[:limit] + "\n[…документ обрезан по длине…]"


def check_individual(doc: Document, reqs: list[Requirement], llm: BaseLLM, stats: Stats,
                     batch_size: int, workers: int, doc_limit: int) -> list[Defect]:
    batches = [reqs[i:i + batch_size] for i in range(0, len(reqs), batch_size)]
    context = _doc_context(doc, doc_limit)

    def run_batch(batch: list[Requirement], depth: int = 0) -> list[dict]:
        name = f"individual_{batch[0].rid}_{batch[-1].rid}"
        try:
            data = llm.ask_json(name, prompts.SYSTEM,
                                prompts.INDIVIDUAL_CHECK % {"reqs": _req_block(doc, batch), "doc": context})
            return [x for x in as_list(data.get("findings")) if isinstance(x, dict)]
        except LLMFatal:
            raise
        except LLMError as e:
            if len(batch) > 1 and depth < 3:  # сломанный пакет делим пополам и проверяем заново
                mid = len(batch) // 2
                return run_batch(batch[:mid], depth + 1) + run_batch(batch[mid:], depth + 1)
            stats.failed_steps.append(f"Проверка {batch[0].rid}–{batch[-1].rid} не выполнена: {e}")
            log(f"  ! пакет {name}: {e}")
            return []

    findings: list[dict] = []
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        for part in pool.map(run_batch, batches):
            findings.extend(part)
    out: list[Defect] = []
    for f in findings:
        d = build_defect(doc, f, "Проверка требования", reqs, stats, "requirement", "unambiguous")
        if d is not None:
            out.append(d)
    return out


# --- проверка набора ---------------------------------------------------------
def req_list(reqs: list[Requirement]) -> str:
    return "\n".join(
        f"{r.rid}{' (' + r.doc_id + ')' if r.doc_id else ''}, строки {r.line_start}–{r.line_end}, {r.kind}: {r.summary}"
        for r in reqs
    )


def check_set(doc: Document, reqs: list[Requirement], llm: BaseLLM, stats: Stats, doc_limit: int) -> list[Defect]:
    try:
        data = llm.ask_json("set", prompts.SYSTEM,
                            prompts.SET_CHECK % {"reqs": req_list(reqs), "doc": _doc_context(doc, doc_limit)})
    except LLMFatal:
        raise
    except LLMError as e:
        stats.failed_steps.append(f"Проверка набора целиком не выполнена: {e}")
        log(f"  ! проверка набора: {e}")
        return []
    out: list[Defect] = []
    for f in as_list(data.get("findings")):
        if not isinstance(f, dict):
            continue
        f.pop("rid", None)
        d = build_defect(doc, f, "Проверка набора", reqs, stats, "set", "complete_set")
        if d is not None:
            d.scope = "set"
            out.append(d)
    return out


# --- итог --------------------------------------------------------------------
VERDICT_TEXT = {
    "no": "Нет — начинать разработку и тестирование по этому документу нельзя",
    "conditional": "Условно — начинать можно после исправления существенных замечаний",
    "yes": "Да — документ готов к разработке и тестированию",
}
QUALITY_RU = {"bad": "плохой", "normal": "средний", "excellent": "хороший"}


def decide(defects: list[Defect]) -> str:
    """Есть critical → «нет». Есть только major → «условно». Иначе «да». Решает код, не модель."""
    active = [d for d in defects if d.critic != "reject"]
    if any(d.severity == "critical" for d in active):
        return "no"
    if any(d.severity == "major" for d in active):
        return "conditional"
    return "yes"


def quality_class(defects: list[Defect]) -> str:
    """Грубая оценка качества документа по числу и серьёзности подтверждённых дефектов."""
    active = [d for d in defects if d.critic != "reject"]
    crit = sum(d.severity == "critical" for d in active)
    major = sum(d.severity == "major" for d in active)
    if crit >= 2 or crit + major >= 6:
        return "bad"
    if crit + major >= 1:
        return "normal"
    return "excellent"


def sort_defects(defects: list[Defect]) -> list[Defect]:
    return sorted(defects, key=lambda d: (SEVERITY_RANK.get(d.severity, 9), d.first_line))
