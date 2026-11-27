"""Нарезка документа на требования R-01, R-02… Модель предлагает, код проверяет по тексту."""

from __future__ import annotations

import re
from dataclasses import dataclass

from . import prompts
from .document import Document, normalize
from .llm import BaseLLM, LLMError, LLMFatal, as_list, log

KINDS = {"functional", "nonfunctional", "data", "integration", "api", "ui", "acceptance", "constraint"}
KIND_RU = {
    "functional": "функц.", "nonfunctional": "нефункц.", "data": "данные", "integration": "интеграция",
    "api": "API", "ui": "интерфейс", "acceptance": "приёмка", "constraint": "ограничение",
}

# явные идентификаторы в начале строки: Ф-1, FR-03, BR-08, НФТ-2, КП-01, AC-02 …
_ID = re.compile(r"^[\s|*\-•\d.)]*\**((?:[A-ZА-ЯЁ]{1,5})-\d{1,4})\**(?=[\s.:|)*]|$)")
CHUNK = 420
OVERLAP = 20


@dataclass
class Requirement:
    rid: str
    doc_id: str | None
    kind: str
    line_start: int
    line_end: int
    quote: str
    summary: str
    loc: str

    def to_dict(self) -> dict:
        return {
            "rid": self.rid, "doc_id": self.doc_id, "kind": self.kind, "line_start": self.line_start,
            "line_end": self.line_end, "quote": self.quote, "summary": self.summary, "loc": self.loc,
        }


def segment(doc: Document, llm: BaseLLM) -> tuple[list[Requirement], list[str]]:
    notes: list[str] = []
    raw: list[dict] = []
    total = len(doc.lines)
    chunks = [(1, total)] if total <= CHUNK + OVERLAP else [
        (s, min(total, s + CHUNK - 1)) for s in range(1, total + 1, CHUNK - OVERLAP)
    ]
    for i, (a, b) in enumerate(chunks, 1):
        name = "segment" if len(chunks) == 1 else f"segment_{i}"
        try:
            data = llm.ask_json(name, prompts.SYSTEM, prompts.SEGMENT % {"doc": doc.numbered(a, b)})
            raw.extend(x for x in as_list(data.get("requirements")) if isinstance(x, dict))
        except LLMFatal:
            raise
        except LLMError as e:
            notes.append(f"Нарезка строк {a}–{b} моделью не удалась ({e}); использованы только явные идентификаторы.")
            log(f"  ! нарезка {a}–{b}: {e}")

    items: list[Requirement] = []
    dropped = 0
    for x in raw:
        req = _validate(doc, x)
        if req is None:
            dropped += 1
            continue
        items.append(req)
    if dropped:
        notes.append(f"Отброшено записей нарезки без опоры на текст: {dropped}.")

    items = _dedupe(items)
    added = _add_explicit_ids(doc, items)
    if added:
        notes.append(f"Добавлено кодом по явным идентификаторам, пропущенным моделью: {added}.")
    items.sort(key=lambda r: (r.line_start, r.line_end))
    for i, r in enumerate(items, 1):
        r.rid = f"R-{i:02d}"
    return items, notes


def _validate(doc: Document, x: dict) -> Requirement | None:
    quote = str(x.get("quote") or "").strip()
    try:
        ls = int(x.get("line_start") or 0)
        le = int(x.get("line_end") or ls)
    except (TypeError, ValueError):
        ls = le = 0
    in_range = 1 <= ls <= len(doc.lines)
    anchor = doc.locate(quote, hint=ls if in_range else None) if quote else None
    if anchor is not None:
        if in_range and abs(anchor.line_start - ls) <= 3:
            le = max(ls, min(le, len(doc.lines)), anchor.line_end)
            ls = min(ls, anchor.line_start)
        else:  # модель ошиблась номером строки — верим тексту
            span = max(0, le - ls) if in_range else 0
            ls, le = anchor.line_start, max(anchor.line_end, min(len(doc.lines), anchor.line_start + min(span, 6)))
    elif in_range:
        le = max(ls, min(le, len(doc.lines)))
        if not doc.text_of(ls, le).strip():
            return None
    else:
        return None
    if le - ls > 25:  # слишком большой кусок — это раздел, а не требование
        le = ls + 25
    text = doc.text_of(ls, le)
    if len(normalize(text)) < 8:
        return None
    doc_id = x.get("doc_id")
    doc_id = str(doc_id).strip() if doc_id not in (None, "", "null", "None") else None
    if doc_id and normalize(doc_id) not in normalize(doc.text_of(max(1, ls - 1), le)):
        doc_id = None  # такого идентификатора рядом в тексте нет
    kind = str(x.get("kind") or "functional").strip().lower()
    summary = _short(str(x.get("summary") or ""), 140) or _short(text)
    return Requirement("", doc_id, kind if kind in KINDS else "functional", ls, le,
                       _short(anchor.quote if anchor else text, 220), summary, doc.where(ls, le))


def _short(text: str, limit: int = 110) -> str:
    text = " ".join(text.replace("|", " ").replace("*", "").split())
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + "…"


def _dedupe(items: list[Requirement]) -> list[Requirement]:
    out: list[Requirement] = []
    seen: set[tuple[int, int]] = set()
    for r in sorted(items, key=lambda r: (r.line_start, r.line_end)):
        key = (r.line_start, r.line_end)
        if key in seen:
            same = next(o for o in out if (o.line_start, o.line_end) == key)
            if normalize(same.quote)[:40] == normalize(r.quote)[:40]:
                continue
        seen.add(key)
        out.append(r)
    return out


def _add_explicit_ids(doc: Document, items: list[Requirement]) -> int:
    covered = set()
    known_ids = {r.doc_id for r in items if r.doc_id}
    for r in items:
        covered.update(range(r.line_start, r.line_end + 1))
    added = 0
    for line in doc.lines:
        if line.kind == "sep" or line.text.lstrip().startswith("#"):
            continue
        m = _ID.match(line.text)
        if not m or m.group(1) in known_ids:
            continue
        if line.n in covered:
            # требование уже выделено, но модель не вернула его идентификатор — дописываем
            for r in items:
                if r.line_start == line.n and not r.doc_id:
                    r.doc_id = m.group(1)
                    known_ids.add(m.group(1))
                    break
            continue
        text = line.text
        items.append(Requirement("", m.group(1), "functional", line.n, line.n, _short(text, 220), _short(text),
                                 doc.where(line.n, line.n)))
        known_ids.add(m.group(1))
        covered.add(line.n)
        added += 1
    return added


def fallback_segment(doc: Document) -> list[Requirement]:
    """Запасной вариант без модели: только строки с явными идентификаторами."""
    items: list[Requirement] = []
    _add_explicit_ids(doc, items)
    for i, r in enumerate(items, 1):
        r.rid = f"R-{i:02d}"
    return items
