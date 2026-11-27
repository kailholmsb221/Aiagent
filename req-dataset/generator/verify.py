"""Проверка датасета: разметка совпадает с текстом документов, нет утечек служебной разметки."""

from __future__ import annotations

import json
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

import docx
import openpyxl


def norm(t: str) -> str:
    t = t.replace("ё", "е").replace("Ё", "Е").replace(" ", " ")
    return re.sub(r"\s+", "", t).lower()


def text_of(path: Path) -> tuple[str, dict]:
    cells = {}
    if path.suffix == ".docx":
        d = docx.Document(str(path))
        parts = [p.text for p in d.paragraphs]
        for t in d.tables:
            for row in t.rows:
                parts += [c.text for c in row.cells]
        return "\n".join(parts), cells
    if path.suffix == ".xlsx":
        wb = openpyxl.load_workbook(str(path))
        parts = []
        for ws in wb.worksheets:
            for row in ws.iter_rows():
                for c in row:
                    if c.value is not None:
                        parts.append(str(c.value))
                        cells[(ws.title, c.coordinate)] = str(c.value)
        return "\n".join(parts), cells
    out = subprocess.run(["pdftotext", "-raw", str(path), "-"], capture_output=True, text=True).stdout
    return out, cells


def main(root="dataset"):
    root = Path(root)
    problems = []
    stats = Counter()
    for lf in sorted((root / "labels").glob("*.json")):
        lab = json.loads(lf.read_text(encoding="utf-8"))
        path = root / lab["file"]
        text, cells = text_of(path)
        nt = norm(text)
        for bad in ("{{", "{p:", "[T]", "[Tg]", "}}"):
            if bad in text:
                problems.append(f"{lab['doc_id']}: служебная разметка «{bad}» в тексте")
        if lab["quality"] == "excellent":
            for bad in ("TBD", "Да / Нет", "и т. п.", "заполнен позже", "Заполняются тестировщиками"):
                if bad in text:
                    problems.append(f"{lab['doc_id']}: в крутом документе найдено «{bad}»")
        raw = json.dumps(lab, ensure_ascii=False)
        for bad in ("{p:", "{{", "[T]", "[Tg]", "[Ta]"):
            if bad in raw:
                problems.append(f"{lab['doc_id']}: служебная разметка «{bad}» в ключе ответов")
        for d in lab["defects"]:
            stats[d["type"]] += 1
            q = norm(d["quote"])
            probe = q[:60] if len(q) > 3 else q
            if lab["format"] == "pdf":
                # pdftotext переносит строки и может разрывать слова дефисом — сравниваем без пробелов
                ok = probe[:40] in nt or q[-30:] in nt
            else:
                ok = probe in nt
            if not ok:
                problems.append(f"{d['id']}: цитата не найдена в документе: «{d['quote'][:60]}»")
            if d.get("fragment") and norm(d["fragment"]) not in nt:
                problems.append(f"{d['id']}: фрагмент «{d['fragment']}» не найден")
            if lab["format"] == "xlsx" and d.get("cell"):
                sheet = re.search(r"лист «([^»]+)»", d["location"]).group(1)
                val = cells.get((sheet[:31], d["cell"]), "")
                if norm(d["quote"])[:40] not in norm(val):
                    problems.append(f"{d['id']}: в ячейке {sheet}!{d['cell']} другой текст")
            if lab["format"] != "xlsx" and not d.get("page"):
                problems.append(f"{d['id']}: не определена страница")
            for r in d.get("related", []):
                if norm(r["quote"])[:40] not in nt:
                    problems.append(f"{d['id']}: связанная цитата не найдена")
    print(f"Документов: {len(list((root / 'labels').glob('*.json')))}, дефектов: {sum(stats.values())}")
    for k, v in stats.most_common():
        print(f"  {k:<30} {v}")
    print(f"Проблем: {len(problems)}")
    for p in problems[:60]:
        print("  -", p)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
