"""Оценка агента проверки требований по ключу ответов датасета.

Ожидается, что агент reqcheck прогнан по документам и его JSON-отчёты лежат в одной папке
под именем <doc_id>.json (например, reports/DOCX-BAD-S01.json).

    python tools/score_reqcheck.py --dataset . --reports reports

Дефект из разметки считается найденным, если у агента есть замечание, цитата которого пересекается
с цитатой или фрагментом дефекта (или с одной из связанных цитат).
"""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter, defaultdict
from pathlib import Path


def norm(t: str) -> str:
    t = (t or "").replace("ё", "е").replace("Ё", "Е").replace(" ", " ")
    t = re.sub(r"[*_`|«»\"“”]", " ", t)
    return re.sub(r"\s+", " ", t).strip().lower()


def overlaps(a: str, b: str, min_len: int = 12) -> bool:
    a, b = norm(a), norm(b)
    if not a or not b:
        return False
    short, long_ = (a, b) if len(a) <= len(b) else (b, a)
    if len(short) < 4:
        return short in long_.split() or short == long_
    if short in long_:
        return True
    # общий фрагмент не короче min_len символов
    for i in range(0, max(1, len(short) - min_len + 1), 4):
        if short[i:i + min_len] in long_ and len(short) >= min_len:
            return True
    return False


def agent_quotes(report: dict) -> list[tuple[dict, list[str]]]:
    out = []
    for d in report.get("defects", []):
        quotes = [a.get("quote", "") for a in d.get("anchors", [])]
        out.append((d, quotes))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", default=".")
    ap.add_argument("--reports", default="reports")
    args = ap.parse_args(argv)
    labels_dir = Path(args.dataset) / "labels"
    reports_dir = Path(args.reports)

    found = Counter()
    total = Counter()
    by_quality = defaultdict(lambda: [0, 0])
    false_alarms_excellent = Counter()
    agent_total = agent_matched = 0
    missing = []
    for lf in sorted(labels_dir.glob("*.json")):
        lab = json.loads(lf.read_text(encoding="utf-8"))
        rp = reports_dir / f"{lab['doc_id']}.json"
        if not rp.exists():
            missing.append(lab["doc_id"])
            continue
        report = json.loads(rp.read_text(encoding="utf-8"))
        agent = agent_quotes(report)
        if lab["quality"] == "excellent":
            for d, _ in agent:
                false_alarms_excellent[d.get("severity", "?")] += 1
            continue
        used = set()
        for dfc in lab["defects"]:
            targets = [dfc["quote"], dfc.get("fragment") or ""] + [r["quote"] for r in dfc.get("related", [])]
            hit = None
            for i, (d, quotes) in enumerate(agent):
                if i in used:  # одно замечание агента засчитывается только одному дефекту
                    continue
                if any(overlaps(q, t) for q in quotes for t in targets if t):
                    hit = i
                    break
            key_t = dfc["type"]
            total[key_t] += 1
            total[f"severity:{dfc['severity']}"] += 1
            by_quality[lab["quality"]][1] += 1
            if hit is not None:
                found[key_t] += 1
                found[f"severity:{dfc['severity']}"] += 1
                by_quality[lab["quality"]][0] += 1
                used.add(hit)
        agent_total += len(agent)
        agent_matched += len(used)

    print("Полнота (recall) — доля заложенных дефектов, которые нашёл агент\n")
    all_found = sum(v for k, v in found.items() if not k.startswith("severity:"))
    all_total = sum(v for k, v in total.items() if not k.startswith("severity:"))
    print(f"Всего: {all_found}/{all_total} = {all_found / max(1, all_total):.0%}")
    for q, (f_, t_) in by_quality.items():
        print(f"  документы «{q}»: {f_}/{t_} = {f_ / max(1, t_):.0%}")
    print("\nПо серьёзности:")
    for s in ("critical", "major", "minor"):
        k = f"severity:{s}"
        print(f"  {s:<9} {found[k]}/{total[k]} = {found[k] / max(1, total[k]):.0%}")
    print("\nПо типам дефектов:")
    for k in sorted((k for k in total if not k.startswith("severity:")), key=lambda k: found[k] / total[k]):
        print(f"  {k:<30} {found[k]:>3}/{total[k]:<3} = {found[k] / total[k]:.0%}")
    print(f"\nЗамечаний агента в плохих и нормальных документах: {agent_total}; совпали с разметкой: {agent_matched}"
          f" ({agent_matched / max(1, agent_total):.0%}). Остальные — не обязательно ложные: проверьте вручную.")
    print(f"Замечаний агента в «крутых» документах (кандидаты в ложные срабатывания): {dict(false_alarms_excellent)}")
    if missing:
        print(f"\nНет отчётов для {len(missing)} документов: {', '.join(missing[:10])}{' …' if len(missing) > 10 else ''}")


if __name__ == "__main__":
    main()
