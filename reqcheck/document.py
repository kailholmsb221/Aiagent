"""Document: строки документа и поиск цитаты в тексте.

Главное правило агента живёт здесь: место дефекта определяет код, а не LLM.
Модель присылает цитату, locate() находит её в тексте и возвращает настоящее место.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from pathlib import Path

from .loader import RawLine, load_file

_DROP = set("*_`#>|«»\"“”„‟'’‘‚")
_DASH = set("‐‑‒–—−")
_SPACE = set("    ​\t")


def _norm_chars(text: str):
    for ch in text:
        if ch in _DROP:
            continue
        if ch in _DASH:
            yield "-"
        elif ch in ("ё", "Ё"):
            yield "е"
        elif ch.isspace() or ch in _SPACE:
            yield " "
        else:
            yield ch.lower()


def normalize(text: str) -> str:
    """Убирает разметку markdown, регистр, разницу ё/е, виды кавычек и тире, лишние пробелы."""
    out: list[str] = []
    for ch in _norm_chars(text or ""):
        if ch == " " and (not out or out[-1] == " "):
            continue
        out.append(ch)
    return "".join(out).strip()


def clean_quote(quote: str) -> str:
    q = re.sub(r"\[\d{1,5}\]\s*", "", quote or "")  # номера строк, если модель их скопировала
    return q.strip().strip("«»\"“”'` ").strip()


@dataclass
class Line:
    n: int  # сквозной номер строки (с 1)
    text: str
    where: str = ""
    kind: str = "text"
    source: str = ""
    file_line: int = 0
    cells: list[tuple[str, str]] | None = None


@dataclass
class Anchor:
    quote: str
    line_start: int
    line_end: int
    loc: str
    verified: bool = True

    def to_dict(self) -> dict:
        return {
            "quote": self.quote,
            "line_start": self.line_start,
            "line_end": self.line_end,
            "loc": self.loc,
            "verified": self.verified,
        }


@dataclass
class Document:
    name: str
    lines: list[Line]
    sources: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        buf: list[str] = []
        owner: list[int] = []
        for idx, line in enumerate(self.lines):
            for ch in _norm_chars(line.text):
                if ch == " " and (not buf or buf[-1] == " "):
                    continue
                buf.append(ch)
                owner.append(idx)
            if buf and buf[-1] != " ":
                buf.append(" ")
                owner.append(idx)
        self._norm = "".join(buf)
        self._owner = owner

    # --- загрузка ---------------------------------------------------------
    @classmethod
    def load(cls, paths: list[Path]) -> "Document":
        multi = len(paths) > 1
        lines: list[Line] = []
        for p in paths:
            raws = load_file(p)
            if multi:
                lines.append(Line(0, f"=== ДОКУМЕНТ: {p.name} ===", p.name, "sep", p.name))
            for r in raws:
                where = r.where
                if multi:
                    part = where or f"строка {r.file_line}"
                    where = f"{p.name} · {part}"
                lines.append(Line(0, r.text, where, r.kind, p.name, r.file_line, r.cells))
        for i, l in enumerate(lines, 1):
            l.n = i
        name = paths[0].name if not multi else "Комплект: " + ", ".join(p.name for p in paths)
        return cls(name, lines, [p.name for p in paths])

    @classmethod
    def from_text(cls, text: str, name: str = "document.md") -> "Document":
        lines = [Line(i, l.rstrip(), "", "text", name, i) for i, l in enumerate(text.splitlines(), 1)]
        return cls(name, lines, [name])

    @property
    def multi(self) -> bool:
        return len(self.sources) > 1

    # --- текст для модели -------------------------------------------------
    def numbered(self, start: int = 1, end: int | None = None) -> str:
        end = end or len(self.lines)
        return "\n".join(f"[{l.n}] {l.text}" for l in self.lines[start - 1:end] if l.text.strip())

    def text_of(self, start: int, end: int) -> str:
        start = max(1, start)
        end = min(len(self.lines), max(start, end))
        return " ".join(l.text.strip() for l in self.lines[start - 1:end] if l.text.strip())

    def clamp(self, n: int) -> int:
        return max(1, min(len(self.lines), int(n)))

    # --- место в документе --------------------------------------------------
    def where(self, start: int, end: int, nq: str = "") -> str:
        a = self.lines[self.clamp(start) - 1]
        b = self.lines[self.clamp(end) - 1]
        if a.kind == "xlsx" and a.cells:
            cell = _best_cell(a.cells, nq) if nq else ""
            sheet = a.where.split(", строка")[0]
            return f"{sheet}, ячейка {cell}" if cell else a.where
        if a.kind == "text" and not a.where.strip():
            return f"строка {a.file_line}" if a.n == b.n else f"строки {a.file_line}–{b.file_line}"
        if a.kind == "text" and self.multi:
            # в комплекте where уже содержит «файл · строка N»
            return a.where if a.n == b.n else f"{a.where}–{b.file_line}"
        if a.kind == "pdf" and b.where != a.where:
            return f"{a.where}–{b.where.split('стр. ')[-1]}"
        return a.where or f"строка {a.n}"

    def locate(self, quote: str, hint: int | None = None) -> Anchor | None:
        """Ищет цитату в документе. Возвращает Anchor с настоящим местом или None."""
        q = clean_quote(quote)
        nq = normalize(q)
        if len(nq) < 3:
            return None
        span = self._find(nq, hint)
        exact = span is not None
        if span is None and ("…" in q or "..." in q):
            parts = [normalize(p) for p in re.split(r"…|\.\.\.", q)]
            parts = sorted((p for p in parts if len(p) >= 12), key=len, reverse=True)
            for p in parts:
                span = self._find(p, hint)
                if span:
                    break
        if span is None:
            span = self._find_window(nq, hint)
        if span is None:
            return None
        ls, le = self._owner[span[0]] + 1, self._owner[span[1] - 1] + 1
        matched = self._norm[span[0]:span[1]]
        text = q if exact else _trim(self.text_of(ls, le))
        return Anchor(text, ls, le, self.where(ls, le, matched), True)

    def _find(self, nq: str, hint: int | None) -> tuple[int, int] | None:
        positions = []
        pos = self._norm.find(nq)
        while pos != -1 and len(positions) < 50:
            positions.append(pos)
            pos = self._norm.find(nq, pos + 1)
        if not positions:
            return None
        if hint is not None and len(positions) > 1:
            positions.sort(key=lambda p: abs(self._owner[p] + 1 - hint))
        return positions[0], positions[0] + len(nq)

    def _find_window(self, nq: str, hint: int | None) -> tuple[int, int] | None:
        """Модель слегка исказила цитату: ищем самое длинное совпадающее окно слов (не меньше 60%)."""
        words = nq.split()
        if len(words) < 5:
            return None
        min_size = max(4, math.ceil(len(words) * 0.6))
        for size in range(len(words) - 1, min_size - 1, -1):
            for start in range(0, len(words) - size + 1):
                sub = " ".join(words[start:start + size])
                if len(sub) < 20:
                    continue
                span = self._find(sub, hint)
                if span:
                    return span
        return None


def _best_cell(cells: list[tuple[str, str]], nq: str) -> str:
    best, best_score = "", 0
    for coord, text in cells:
        nt = normalize(text)
        if not nt:
            continue
        if nq and (nq in nt or nt in nq):
            score = min(len(nq), len(nt)) + 1000
        else:
            score = len(set(nq.split()) & set(nt.split()))
        if score > best_score:
            best, best_score = coord, score
    return best


def _trim(text: str, limit: int = 320) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + " …"
