"""Любой формат → список строк с указанием места (страница, раздел, ячейка)."""

from __future__ import annotations

import datetime as _dt
from dataclasses import dataclass
from pathlib import Path

TEXT_EXT = {".md", ".markdown", ".txt", ".text", ".rst", ".csv", ".json", ".yaml", ".yml"}
SUPPORTED = TEXT_EXT | {".pdf", ".docx", ".xlsx", ".xlsm"}


class LoadError(Exception):
    pass


@dataclass
class RawLine:
    text: str
    where: str = ""  # человекочитаемое место без номера строки
    kind: str = "text"  # text | pdf | docx | xlsx
    file_line: int = 0  # номер строки в исходном файле (для текстовых форматов)
    cells: list[tuple[str, str]] | None = None  # для Excel: (адрес ячейки, текст)


def load_file(path: Path) -> list[RawLine]:
    if not path.is_file():
        raise LoadError(f"Файл не найден: {path}")
    ext = path.suffix.lower()
    if ext == ".pdf":
        lines = _load_pdf(path)
    elif ext == ".docx":
        lines = _load_docx(path)
    elif ext in (".xlsx", ".xlsm"):
        lines = _load_xlsx(path)
    elif ext in TEXT_EXT or ext == "":
        lines = _load_text(path)
    elif ext == ".doc":
        raise LoadError(f"Старый формат .doc не поддерживается: сохраните {path.name} как .docx или .pdf")
    else:
        raise LoadError(f"Формат {ext} не поддерживается. Поддерживаются: {', '.join(sorted(SUPPORTED))}")
    if not any(l.text.strip() for l in lines):
        raise LoadError(f"В файле {path.name} нет текста")
    return lines


def _load_text(path: Path) -> list[RawLine]:
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "utf-16", "cp1251"):
        try:
            text = raw.decode(enc)
            break
        except (UnicodeDecodeError, UnicodeError):
            continue
    else:
        text = raw.decode("utf-8", "replace")
    return [RawLine(l.rstrip(), "", "text", i) for i, l in enumerate(text.splitlines(), 1)]


def _load_pdf(path: Path) -> list[RawLine]:
    try:
        from pypdf import PdfReader
    except ImportError:  # pragma: no cover
        raise LoadError("Для PDF нужен пакет pypdf: pip install -r requirements.txt") from None
    try:
        reader = PdfReader(str(path))
    except Exception as e:
        raise LoadError(f"Не удалось открыть PDF {path.name}: {e}") from None
    out: list[RawLine] = []
    for pno, page in enumerate(reader.pages, 1):
        try:
            text = page.extract_text() or ""
        except Exception:
            text = ""
        for l in text.splitlines():
            if l.strip():
                out.append(RawLine(l.rstrip(), f"стр. {pno}", "pdf"))
    if not out:
        raise LoadError(
            f"В PDF {path.name} нет текстового слоя (похоже, это скан). "
            "Распознайте текст (OCR) или передайте документ в .docx / .md."
        )
    return out


def _load_docx(path: Path) -> list[RawLine]:
    try:
        import docx
        from docx.table import Table
        from docx.text.paragraph import Paragraph
    except ImportError:  # pragma: no cover
        raise LoadError("Для Word нужен пакет python-docx: pip install -r requirements.txt") from None
    try:
        d = docx.Document(str(path))
    except Exception as e:
        raise LoadError(f"Не удалось открыть Word-файл {path.name}: {e}") from None
    out: list[RawLine] = []
    section = ""
    tno = 0
    for child in d.element.body.iterchildren():
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "p":
            p = Paragraph(child, d)
            text = " ".join(p.text.split())
            if not text:
                continue
            try:
                style = (p.style.name or "").lower()
            except Exception:
                style = ""
            if style.startswith(("heading", "заголовок", "title", "название")):
                digits = "".join(ch for ch in style if ch.isdigit())
                level = min(int(digits), 5) if digits else 1
                section = text
                out.append(RawLine("#" * level + " " + text, f"раздел «{text}»", "docx"))
            else:
                bullet = "- " if ("list" in style or "спис" in style) else ""
                where = f"раздел «{section}»" if section else "начало документа"
                out.append(RawLine(bullet + text, where, "docx"))
        elif tag == "tbl":
            tno += 1
            t = Table(child, d)
            for rno, row in enumerate(t.rows, 1):
                cells: list[str] = []
                seen = set()
                try:
                    row_cells = list(row.cells)
                except Exception:
                    row_cells = []
                for c in row_cells:
                    if id(c._tc) in seen:  # объединённые ячейки повторяются
                        continue
                    seen.add(id(c._tc))
                    cells.append(" ".join(c.text.split()))
                if not any(cells):
                    continue
                base = f"раздел «{section}», " if section else ""
                out.append(RawLine("| " + " | ".join(cells) + " |", f"{base}таблица {tno}, строка {rno}", "docx"))
    return out


def _cell_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, _dt.datetime):
        return value.date().isoformat() if value.time() == _dt.time(0, 0) else value.isoformat(sep=" ")
    if isinstance(value, _dt.date):
        return value.isoformat()
    return " ".join(str(value).split())


def _load_xlsx(path: Path) -> list[RawLine]:
    try:
        import openpyxl
    except ImportError:  # pragma: no cover
        raise LoadError("Для Excel нужен пакет openpyxl: pip install -r requirements.txt") from None
    try:
        wb = openpyxl.load_workbook(str(path), data_only=True)
    except Exception as e:
        raise LoadError(f"Не удалось открыть Excel-файл {path.name}: {e}") from None
    out: list[RawLine] = []
    for ws in wb.worksheets:
        hidden = "" if ws.sheet_state == "visible" else " (скрытый)"
        out.append(RawLine(f"# Лист «{ws.title}»{hidden}", f"лист «{ws.title}»", "xlsx"))
        for row in ws.iter_rows():
            cells = [(c.coordinate, _cell_text(c.value)) for c in row if _cell_text(c.value)]
            if not cells:
                continue
            text = " | ".join(v for _, v in cells)
            out.append(RawLine(text, f"лист «{ws.title}», строка {row[0].row}", "xlsx", cells=cells))
    return out
