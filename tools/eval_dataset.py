#!/usr/bin/env python3
"""Прогон агента по датасету с сохранением прогресса.

    python tools/eval_dataset.py --split train --per-class 2        # быстрая проба: по 2 документа каждого качества
    python tools/eval_dataset.py --split train                      # вся обучающая часть (96 документов)
    python tools/eval_dataset.py --split test --out eval_runs/test  # слепой прогон — один раз, в самом конце

Что важно:
- агент не видит ни имени файла, ни папки: документ копируется во временный файл с нейтральным именем
  (в исходных именах зашито качество: DOCX-BAD-…, папка bad/). В запросы к модели имя файла не входит вовсе;
- прогон можно прервать и продолжить: готовые отчёты пропускаются;
- отчёты ложатся в <out>/<doc_id>.md и .json, их потом читает tools/score.py.
"""

from __future__ import annotations

import argparse
import csv
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from reqcheck import pipeline  # noqa: E402
from reqcheck.config import Settings, load_env  # noqa: E402
from reqcheck.llm import LLMError, LLMFatal  # noqa: E402
from reqcheck.loader import LoadError  # noqa: E402

QUALITY = {"плохой": "bad", "нормальный": "normal", "крутой": "excellent"}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dataset", default=str(ROOT / "req-dataset" / "dataset"))
    ap.add_argument("--split", choices=["train", "test", "all"], default="train")
    ap.add_argument("--out", default="")
    ap.add_argument("--per-class", type=int, default=0, help="взять по N документов каждого качества")
    ap.add_argument("--quality", default="", help="bad,normal,excellent")
    ap.add_argument("--format", default="", help="docx,xlsx,pdf")
    ap.add_argument("--only", default="", help="идентификаторы документов через запятую")
    ap.add_argument("--mode", choices=["full", "fast"], default="")
    ap.add_argument("--cache", action="store_true")
    args = ap.parse_args(argv)

    load_env()
    settings = Settings.from_env()
    if args.mode:
        settings.mode = args.mode
    if args.cache:
        settings.cache = True

    base = Path(args.dataset)
    split = {r["doc_id"]: r["split"] for r in csv.DictReader(open(base / "split.csv", encoding="utf-8-sig"))}
    rows = list(csv.DictReader(open(base / "manifest.csv", encoding="utf-8-sig")))
    want_q = {q.strip() for q in args.quality.split(",") if q.strip()}
    want_f = {f.strip() for f in args.format.split(",") if f.strip()}
    only = {x.strip() for x in args.only.split(",") if x.strip()}
    picked, per = [], {}
    for r in rows:
        q = QUALITY.get(r["quality"], r["quality"])
        if only and r["doc_id"] not in only:
            continue
        if not only and args.split != "all" and split.get(r["doc_id"]) != args.split:
            continue
        if want_q and q not in want_q or want_f and r["format"] not in want_f:
            continue
        if args.per_class and per.get(q, 0) >= args.per_class:
            continue
        per[q] = per.get(q, 0) + 1
        picked.append(r)

    out = Path(args.out or ROOT / "eval_runs" / args.split)
    out.mkdir(parents=True, exist_ok=True)
    print(f"Документов к прогону: {len(picked)} → {out}")
    done = failed = 0
    for i, r in enumerate(picked, 1):
        target = out / f"{r['doc_id']}.md"
        if target.with_suffix(".json").is_file():
            done += 1
            continue
        src = base / r["file"]
        t0 = time.time()
        with tempfile.TemporaryDirectory() as tmp:
            neutral = Path(tmp) / f"document{src.suffix.lower()}"
            shutil.copyfile(src, neutral)
            try:
                res = pipeline.run([neutral], target, settings)
            except LLMFatal as e:
                print(f"Остановка: {e}", file=sys.stderr)
                return 3
            except (LLMError, LoadError) as e:
                failed += 1
                print(f"[{i}/{len(picked)}] {r['doc_id']}: не удалось — {e}", file=sys.stderr)
                continue
        done += 1
        a = res.active
        print(f"[{i}/{len(picked)}] {r['doc_id']}: {res.verdict}, качество {res.quality}, "
              f"дефектов {len(a)} (🔴 {sum(d.severity == 'critical' for d in a)}), {time.time() - t0:.0f} с")
    print(f"Готово: {done}, не удалось: {failed}. Теперь: python tools/score.py --reports {out} --split {args.split}")
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    from reqcheck import console

    console.setup()
    sys.exit(main())
