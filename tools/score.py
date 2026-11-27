#!/usr/bin/env python3
"""Строгая оценка агента по ключу ответов.

    python tools/score.py --reports eval_runs/train --split train
    python tools/score.py --reports eval_runs/sets --labels examples/sets/labels      # комплекты документов

Чем отличается от req-dataset/tools/score_reqcheck.py:
- совпадение считается по словам, а не по любым 12 символам: цитата агента должна покрывать не меньше 60%
  слов эталонной цитаты (или наоборот), и «цитата на весь абзац» не засчитывается;
- дефекты уровня документа, у которых нет естественной цитаты (нет версии, приоритетов, глоссария, ID),
  засчитываются по нарушенному свойству;
- кроме полноты считаются: согласие по серьёзности, ложные срабатывания на «крутых» документах
  (только критичные и существенные), доля серьёзных замечаний агента, совпавших с разметкой,
  и точность определения качества документа (плохой / средний / хороший).
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# ключи свойств в разметке → ключи агента
CRIT = {"set_consistent": "consistent", "set_complete": "complete_set", "set_validatable": "validatable",
        "set_comprehensible": "comprehensible", "set_feasible": "feasible_set"}
GROUPS = [{"unambiguous", "verifiable", "comprehensible"}, {"complete", "complete_set", "validatable"},
          {"consistent", "correct"}, {"appropriate", "feasible", "feasible_set"},
          {"conforming", "traceable"}, {"ranked"}, {"modifiable"}, {"necessary"}, {"singular"}]


def group(c: str) -> int:
    c = CRIT.get(c, c)
    return next((i for i, g in enumerate(GROUPS) if c in g), -1)


def toks(text: str) -> set[str]:
    t = (text or "").lower().replace("ё", "е")
    return {w for w in re.findall(r"[0-9a-zа-я]+", t) if len(w) > 1 or w.isdigit()}


def quote_hit(agent_quote: str, target: str) -> bool:
    a, t = toks(agent_quote), toks(target)
    if not a or not t:
        return False
    common = len(a & t)
    if len(a) > max(40, 4 * len(t)):  # процитирован целый абзац — так «найти» можно что угодно
        return False
    need = min(3, len(t), len(a))
    return common >= need and common / min(len(a), len(t)) >= 0.6


def is_found(label: dict, agent_defect: dict) -> bool:
    quotes = [a.get("quote", "") for a in agent_defect.get("anchors", [])]
    targets = [label.get("quote", "")] + [r.get("quote", "") for r in label.get("related", [])]
    if label.get("scope") == "document":  # отсутствие чего-либо: достаточно того же свойства
        if group(label.get("criterion", "")) == group(agent_defect.get("criterion", "")) != -1:
            return True
    frag = label.get("fragment") or ""
    for q in quotes:
        for t in targets:
            if quote_hit(q, t):
                return True
        if frag and len(toks(frag)) >= 2 and toks(frag) <= toks(q) and len(toks(q)) <= 40:
            return True
    return False


def pct(a: int, b: int) -> str:
    return f"{a}/{b} = {a / b:.0%}" if b else "—"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dataset", default=str(ROOT / "req-dataset" / "dataset"))
    ap.add_argument("--labels", default="", help="папка с ключами ответов (по умолчанию <dataset>/labels)")
    ap.add_argument("--reports", required=True, help="папка с отчётами агента <doc_id>.json")
    ap.add_argument("--split", choices=["train", "test", "all"], default="all")
    ap.add_argument("--json", default="", help="куда сохранить сводку в JSON")
    args = ap.parse_args(argv)

    labels_dir = Path(args.labels) if args.labels else Path(args.dataset) / "labels"
    split = {}
    split_file = Path(args.dataset) / "split.csv"
    if not args.labels and split_file.is_file():
        split = {r["doc_id"]: r["split"] for r in csv.DictReader(open(split_file, encoding="utf-8-sig"))}

    found, total = Counter(), Counter()
    sev_agree = sev_total = 0
    serious_agent = serious_matched = 0
    excellent_docs = excellent_clean = 0
    false_alarms = Counter()
    confusion = defaultdict(Counter)
    verdicts = defaultdict(Counter)
    missing, docs = [], 0
    for lf in sorted(labels_dir.glob("*.json")):
        # Фильтруем по имени до чтения ключа: оценка train не открывает test-разметку.
        if split and args.split != "all" and split.get(lf.stem) != args.split:
            continue
        lab = json.loads(lf.read_text(encoding="utf-8"))
        rp = Path(args.reports) / f"{lab['doc_id']}.json"
        if not rp.is_file():
            missing.append(lab["doc_id"])
            continue
        docs += 1
        rep = json.loads(rp.read_text(encoding="utf-8"))
        agent = rep.get("defects", [])
        quality = lab.get("quality", "")
        confusion[quality][rep.get("quality_class", "?")] += 1
        verdicts[quality][rep.get("verdict", "?")] += 1
        if quality == "excellent":
            excellent_docs += 1
            serious = [d for d in agent if d.get("severity") in ("critical", "major")]
            excellent_clean += not serious
            for d in serious:
                false_alarms[d["severity"]] += 1
            continue
        used: set[int] = set()
        for dfc in lab["defects"]:
            keys = [dfc["type"], f"severity:{dfc['severity']}", f"quality:{quality}", f"format:{lab.get('format', '?')}", "all"]
            for k in keys:
                total[k] += 1
            hit = next((i for i, d in enumerate(agent) if i not in used and is_found(dfc, d)), None)
            if hit is None:
                continue
            used.add(hit)
            for k in keys:
                found[k] += 1
            sev_total += 1
            sev_agree += agent[hit].get("severity") == dfc["severity"]
        for i, d in enumerate(agent):
            if d.get("severity") in ("critical", "major"):
                serious_agent += 1
                serious_matched += i in used

    if not docs:
        print(f"Нет отчётов в {args.reports} для выбранной части. Сначала: python tools/eval_dataset.py", file=sys.stderr)
        return 2
    print(f"Документов оценено: {docs}" + (f" (часть: {args.split})" if split else ""))
    print(f"\nПОЛНОТА — доля заложенных дефектов, найденных агентом: {pct(found['all'], total['all'])}")
    for s in ("critical", "major", "minor"):
        print(f"  {s:<9} {pct(found['severity:' + s], total['severity:' + s])}")
    for k in sorted(k for k in total if k.startswith(("quality:", "format:"))):
        print(f"  {k:<18} {pct(found[k], total[k])}")
    print("\nПо типам дефектов (сверху — что агент находит хуже всего):")
    types = [k for k in total if ":" not in k and k != "all"]
    for k in sorted(types, key=lambda k: found[k] / total[k]):
        print(f"  {k:<30} {pct(found[k], total[k])}")
    print(f"\nСЕРЬЁЗНОСТЬ совпала с разметкой у найденных дефектов: {pct(sev_agree, sev_total)}")
    print(f"ТОЧНОСТЬ (нижняя граница): серьёзных замечаний агента, совпавших с разметкой: {pct(serious_matched, serious_agent)}")
    print("  остальные не обязательно ложные — в разметке только заложенные дефекты; проверьте выборочно вручную")
    if excellent_docs:
        print(f"\nЛОЖНЫЕ СРАБАТЫВАНИЯ на «крутых» документах: 🔴 {false_alarms['critical']}, 🟠 {false_alarms['major']} "
              f"на {excellent_docs} документов; без серьёзных замечаний: {pct(excellent_clean, excellent_docs)}")
    right = sum(confusion[q][q] for q in confusion)
    print(f"\nКАЧЕСТВО ДОКУМЕНТА определено верно: {pct(right, docs)}")
    for q in ("bad", "normal", "excellent"):
        if q in confusion:
            print(f"  разметка {q:<9} → агент: {dict(confusion[q])}; итог: {dict(verdicts[q])}")
    if missing:
        print(f"\nНет отчётов для {len(missing)} документов: {', '.join(missing[:8])}{' …' if len(missing) > 8 else ''}")
    if args.json:
        Path(args.json).write_text(json.dumps({
            "docs": docs, "recall": {k: [found[k], total[k]] for k in total}, "severity_agreement": [sev_agree, sev_total],
            "serious_matched": [serious_matched, serious_agent], "false_alarms_excellent": dict(false_alarms),
            "excellent_clean": [excellent_clean, excellent_docs],
            "quality_confusion": {q: dict(c) for q, c in confusion.items()},
        }, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    from reqcheck import console

    console.setup()
    sys.exit(main())
