"""Генерация датасета: 120 документов (DOCX/XLSX/PDF) с разметкой заложенных дефектов.

Запуск:  python -m generator.main --out ../dataset [--only N] [--seed 2026]
"""

from __future__ import annotations

import argparse
import csv
import json
import random
import re
import shutil
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

from pypdf import PdfReader

from .arrange import TEMPLATES, xlsx_layout
from .compose import LEVELS, build_parts, inject
from .feature import validate
from .features_all import FEATURES
from .model import HOOK, fmt_params
from .render import render_docx, render_pdf, render_xlsx

QUALITY_RU = {"bad": "плохой", "normal": "нормальный", "excellent": "крутой"}
QCODE = {"bad": "BAD", "normal": "NRM", "excellent": "EXC"}
SIZE_RU = {"small": "4–6 стр.", "large": "~10 стр."}
TARGET = {"small": (4, 6), "large": (10, 11)}

TYPE_RU = {
    "vague_wording": "Размытая формулировка", "tbd_placeholder": "Заглушка TBD", "missing_error_handling": "Нет обработки ошибки",
    "open_list": "Открытое перечисление", "implementation_detail": "Лишнее проектное решение", "not_singular": "Неединичное требование",
    "duplicate_requirement": "Дублирование", "unverifiable_requirement": "Непроверяемое требование", "unverifiable_nfr": "Непроверяемое НФТ",
    "inconsistent_terminology": "Разнобой терминов", "contradiction_value": "Противоречие значений",
    "contradiction_acceptance": "Критерий приёмки противоречит требованию", "contradiction_goal_nfr": "Цель противоречит НФТ",
    "api_wrong_http_method": "Неверный HTTP-метод", "api_type_mismatch": "Несогласованный тип поля API", "unit_mismatch": "Смешение единиц",
    "missing_api_method": "Нет метода API", "contradiction_status_code": "Противоречие в кодах ответа", "empty_section": "Пустой раздел",
    "missing_acceptance_criteria": "Нет критериев приёмки", "undefined_term": "Неопределённое сокращение", "missing_priority": "Нет приоритетов",
    "missing_requirement_ids": "Нет идентификаторов требований", "missing_version": "Нет версии документа",
    "unfilled_review": "Не заполнены ревью и согласование", "missing_glossary": "Нет глоссария",
}
CRITERIA = {
    "necessary": ("Необходимость", "ISO/IEC/IEEE 29148 §5.2.5 a"), "appropriate": ("Уместный уровень (без проектных решений)", "ISO/IEC/IEEE 29148 §5.2.5 b"),
    "unambiguous": ("Однозначность", "ISO/IEC/IEEE 29148 §5.2.5 c; IEEE 830 §4.3.2"), "complete": ("Полнота", "ISO/IEC/IEEE 29148 §5.2.5 d; IEEE 830 §4.3.3"),
    "singular": ("Единичность", "ISO/IEC/IEEE 29148 §5.2.5 e"), "feasible": ("Выполнимость", "ISO/IEC/IEEE 29148 §5.2.5 f"),
    "verifiable": ("Проверяемость", "ISO/IEC/IEEE 29148 §5.2.5 g; IEEE 830 §4.3.6"), "correct": ("Корректность", "ISO/IEC/IEEE 29148 §5.2.5 h"),
    "conforming": ("Соответствие шаблону и терминологии", "ISO/IEC/IEEE 29148 §5.2.5 i"),
    "set_complete": ("Полнота набора", "ISO/IEC/IEEE 29148 §5.2.6 a"), "set_consistent": ("Непротиворечивость", "ISO/IEC/IEEE 29148 §5.2.6 b; IEEE 830 §4.3.4"),
    "set_comprehensible": ("Понятность", "ISO/IEC/IEEE 29148 §5.2.6 d"), "set_validatable": ("Возможность валидации", "ISO/IEC/IEEE 29148 §5.2.6 e"),
    "ranked": ("Ранжирование", "IEEE 830 §4.3.5"), "modifiable": ("Модифицируемость", "IEEE 830 §4.3.7"), "traceable": ("Трассируемость", "IEEE 830 §4.3.8"),
}
SEV_RU = {"critical": "критично", "major": "существенно", "minor": "незначительно"}


# ---------------------------------------------------------------- план

def plan(seed: int) -> list[dict]:
    rng = random.Random(seed)
    slots = []
    for fmt in ("docx", "xlsx", "pdf"):
        for q in ("bad", "normal", "excellent"):
            slots += [dict(fmt=fmt, quality=q, size="small")] * 10
    large = {"docx": dict(bad=4, normal=3, excellent=3), "xlsx": dict(bad=3, normal=4, excellent=3), "pdf": dict(bad=3, normal=3, excellent=4)}
    for fmt, d in large.items():
        for q, n in d.items():
            slots += [dict(fmt=fmt, quality=q, size="large")] * n
    slots = [dict(s) for s in slots]
    for _ in range(5000):
        rng.shuffle(slots)
        groups = [slots[i * 4:(i + 1) * 4] for i in range(len(FEATURES))]
        if all(len({g["quality"] for g in grp}) >= 2 and len({g["fmt"] for g in grp}) >= 2 and sum(g["size"] == "large" for g in grp) <= 2
               and len({(g["fmt"], g["quality"]) for g in grp}) == len(grp)
               for grp in groups):
            break
    out = []
    counters = Counter()
    for fi, grp in enumerate(groups):
        for k, s in enumerate(grp):
            s["feature"] = FEATURES[fi]
            s["seed"] = seed * 1000 + fi * 10 + k
            s["template"] = ["bank", "ieee", "agile"][(fi + k) % 3] if s["fmt"] != "xlsx" else ["register", "matrix"][(fi + k) % 2]
            out.append(s)
    out.sort(key=lambda s: (s["fmt"], ["bad", "normal", "excellent"].index(s["quality"]), s["size"], s["feature"].key))
    for s in out:
        key = (s["fmt"], s["quality"], s["size"])
        counters[key] += 1
        s["doc_id"] = f"{s['fmt'].upper()}-{QCODE[s['quality']]}-{'S' if s['size'] == 'small' else 'L'}{counters[key]:02d}"
    return out


# ---------------------------------------------------------------- генерация одного документа

def build(slot: dict, level: int, path: Path, scale: float = 0.0):
    f = slot["feature"]
    rng = random.Random(slot["seed"])
    parts = build_parts(f, level, slot["quality"], rng)
    inject(parts, slot["quality"], slot["size"], rng)
    title = f"{f.title} — требования"
    if slot["fmt"] == "xlsx":
        sheets = xlsx_layout(parts, slot["template"], rng)
        render_xlsx(sheets, path, f)
    else:
        d = TEMPLATES[slot["template"]](parts, rng)
        (render_docx if slot["fmt"] == "docx" else render_pdf)(d.blocks, path, slot["template"], title, scale)
    return parts


def to_pdf(path: Path, tmp: Path) -> Path:
    if path.suffix == ".pdf":
        return path
    subprocess.run(["soffice", f"-env:UserInstallation=file://{tmp}/lo_profile", "--headless", "--convert-to", "pdf",
                    "--outdir", str(tmp), str(path)], capture_output=True, timeout=180, check=True)
    return tmp / (path.stem + ".pdf")


def generate(slot: dict, out_dir: Path, tmp: Path, log=print) -> dict:
    fmt = slot["fmt"]
    folder = out_dir / fmt / slot["quality"]
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{slot['doc_id']}_{slot['feature'].key}.{fmt}"
    lo, hi = TARGET[slot["size"]]
    level = 2 if slot["size"] == "small" else 7
    tried: dict[int, int] = {}
    best = None
    for _ in range(6):
        parts = build(slot, level, path)
        pdf = to_pdf(path, tmp)
        pages = len(PdfReader(str(pdf)).pages)
        tried[level] = pages
        if lo <= pages <= hi:
            best = (level, pages)
            break
        nxt = level + 1 if pages < lo else level - 1
        if nxt < 0 or nxt >= len(LEVELS) or nxt in tried:
            break
        level = nxt
    scale = 0.0
    top = len(LEVELS) - 1
    if best is None and slot["fmt"] != "xlsx" and tried.get(top, 0) < lo:
        # контента на максимальном уровне мало — увеличиваем кегль (11–12 pt — обычный размер для ТЗ)
        for scale in (0.5, 1.0, 1.5, 2.0):
            parts = build(slot, top, path, scale)
            pdf = to_pdf(path, tmp)
            pages = len(PdfReader(str(pdf)).pages)
            if lo <= pages <= hi:
                best, level = (top, pages), top
                break
            if pages > hi:
                break
    if best is None:  # ближайший к цели уровень
        scale = 0.0
        mid = (lo + hi) / 2
        level = min(tried, key=lambda l: (abs(tried[l] - mid), -l))
        if level != max(tried, key=lambda l: l) or tried[level] != pages:
            parts = build(slot, level, path)
            pdf = to_pdf(path, tmp)
        pages = len(PdfReader(str(pdf)).pages)
        log(f"  ! {slot['doc_id']}: {pages} стр. вне диапазона {lo}–{hi} (уровни {tried})")
    labels = finalize_labels(slot, parts, pdf, path)
    return dict(path=path, pages=pages, level=level, parts=parts, labels=labels, scale=scale)


# ---------------------------------------------------------------- разметка

def _norm(t: str) -> str:
    t = t.replace("ё", "е").replace("Ё", "Е").replace(" ", " ").replace("«", '"').replace("»", '"')
    return re.sub(r"\s+", "", t).lower()


def _page_of(pages_norm: list[str], *texts: str) -> int | None:
    for t in texts:
        n = _norm(t or "")
        for probe in (n[:60], n[:30], n[-30:], n[:15]):
            if len(probe) < 4:
                continue
            for i, page in enumerate(pages_norm, 1):
                if probe in page:
                    return i
    return None


def _pdf_pages(pdf: Path) -> list[str]:
    n = len(PdfReader(str(pdf)).pages)
    out = []
    for i in range(1, n + 1):
        t = subprocess.run(["pdftotext", "-raw", "-f", str(i), "-l", str(i), str(pdf), "-"], capture_output=True, text=True).stdout
        out.append(_norm(t))
    return out


def finalize_labels(slot, parts, pdf: Path, path: Path) -> list[dict]:
    pages_norm = _pdf_pages(pdf)
    out = []
    problems = []
    for i, lab in enumerate(parts.labels, 1):
        main = lab.els[0]
        if not main.where or not main.text:
            problems.append(f"{lab.type}: элемент не попал в документ")
            continue
        related = []
        for r in lab.related:
            if r.where and r.text:
                related.append(dict(location=r.where, requirement_id=r.rid or None, quote=r.text[:400],
                                    page=_page_of(pages_norm, r.text) if slot["fmt"] != "xlsx" else None))
        if lab.type == "contradiction_acceptance":
            lab.fragment = main.text
        if lab.type == "inconsistent_terminology":
            syn = parts.f.TS[main.mods.syn] if main.mods.syn is not None else None
            if syn:
                lab.fragment = next((form for form in syn if form.lower() in main.text.lower()), syn[0])
        def clean(t):
            if not t:
                return t
            t = fmt_params(t, parts.f.P, {})
            t = HOOK.sub(lambda m: m.group(2).partition("|")[0] if m.group(1) in "tna" else m.group(2).lstrip("; "), t)
            return t.replace("[Tg]", parts.f.T[1]).replace("[Ta]", parts.f.T[2] if len(parts.f.T) > 2 else parts.f.T[0]).replace("[T]", parts.f.T[0])
        lab.description, lab.fix = clean(lab.description), clean(lab.fix)
        if lab.type not in ("contradiction_acceptance", "inconsistent_terminology"):
            lab.fragment = clean(lab.fragment)
        crit_ru, iso = CRITERIA[lab.criterion]
        page = _page_of(pages_norm, main.text, lab.fragment) if slot["fmt"] != "xlsx" else None
        if page is None and slot["fmt"] != "xlsx" and lab.type == "missing_version":
            page = 1
        if page is None and slot["fmt"] != "xlsx":
            m = re.search(r"раздел «([^»]+)»", main.where)
            if m:
                page = _page_of(pages_norm, m.group(1))  # страница начала раздела
        out.append(dict(
            id=f"{slot['doc_id']}-D{i:02d}", type=lab.type, type_ru=TYPE_RU[lab.type], criterion=lab.criterion,
            criterion_ru=crit_ru, standard=iso, severity=lab.severity, severity_ru=SEV_RU[lab.severity], scope=lab.scope,
            requirement_ids=[e.rid for e in lab.els if e.rid], location=main.where,
            cell=main.cell or None, page=page, quote=main.text[:400], fragment=lab.fragment or None,
            also=[dict(location=e.where, quote=e.text[:300]) for e in lab.els[1:] if e.where],
            related=related, description=lab.description, fix=lab.fix))
    if problems:
        raise RuntimeError(f"{slot['doc_id']}: метки без места в документе: {problems}")
    return out


# ---------------------------------------------------------------- запуск

def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="dataset")
    ap.add_argument("--seed", type=int, default=2026)
    ap.add_argument("--only", help="сгенерировать только документы, чьи ID начинаются так (через запятую)")
    args = ap.parse_args(argv)

    errs = [e for f in FEATURES for e in validate(f)]
    if errs:
        print("\n".join(errs))
        return 1
    out_dir = Path(args.out)
    slots = plan(args.seed)
    if args.only:
        prefixes = args.only.split(",")
        slots = [s for s in slots if any(s["doc_id"].startswith(p) for p in prefixes)]
    (out_dir / "labels").mkdir(parents=True, exist_ok=True)
    rows = []
    with tempfile.TemporaryDirectory() as tmpd:
        tmp = Path(tmpd)
        for n, slot in enumerate(slots, 1):
            res = generate(slot, out_dir, tmp)
            f = slot["feature"]
            sev = Counter(l["severity"] for l in res["labels"])
            rel = res["path"].relative_to(out_dir).as_posix()
            label_doc = dict(
                doc_id=slot["doc_id"], file=rel, format=slot["fmt"], quality=slot["quality"], quality_ru=QUALITY_RU[slot["quality"]],
                size=slot["size"], pages=res["pages"], template=slot["template"], feature_key=f.key, feature=f.title,
                requirements=dict(functional=len(res["parts"].fr), nonfunctional=len(res["parts"].nfr), acceptance=len(res["parts"].ac)),
                defects_total=len(res["labels"]), severity_counts=dict(sev), defects=res["labels"])
            (out_dir / "labels" / f"{slot['doc_id']}.json").write_text(json.dumps(label_doc, ensure_ascii=False, indent=2), encoding="utf-8")
            rows.append(dict(doc_id=slot["doc_id"], file=rel, labels=f"labels/{slot['doc_id']}.json", format=slot["fmt"],
                             quality=QUALITY_RU[slot["quality"]], size=SIZE_RU[slot["size"]], pages=res["pages"],
                             template=slot["template"], feature=f.title, functional_reqs=len(res["parts"].fr),
                             nonfunctional_reqs=len(res["parts"].nfr), defects=len(res["labels"]),
                             critical=sev.get("critical", 0), major=sev.get("major", 0), minor=sev.get("minor", 0),
                             defect_types="; ".join(sorted({l["type"] for l in res["labels"]}))))
            print(f"[{n}/{len(slots)}] {slot['doc_id']:<14} {res['pages']:>2} стр. ур.{res['level']}{'+' + str(res['scale']) if res['scale'] else ''}  дефектов {len(res['labels']):>2}  {f.title}", flush=True)
    manifest = out_dir / "manifest.csv"
    existing = []
    if args.only and manifest.exists():
        with manifest.open(encoding="utf-8-sig") as fh:
            existing = [r for r in csv.DictReader(fh) if r["doc_id"] not in {x["doc_id"] for x in rows}]
    all_rows = sorted(existing + rows, key=lambda r: r["doc_id"])
    with manifest.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(all_rows)
    return 0


if __name__ == "__main__":
    sys.exit(main())
