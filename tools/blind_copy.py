#!/usr/bin/env python3
"""Обезличенная копия документов для слепой проверки.

В исходном датасете ответ зашит в имя: папка bad/normal/excellent и идентификатор вида DOCX-BAD-S01.
Скрипт копирует документы под нейтральными именами doc_001.pdf, doc_002.docx… в случайном порядке,
а соответствие «новое имя → исходный документ → качество» пишет в отдельный файл-ключ.
Ключ держите отдельно и открывайте только после прогона.

    python tools/blind_copy.py --split test --out blind --key blind_key.csv
    python run.py blind/doc_001.pdf reports/doc_001.md
"""

from __future__ import annotations

import argparse
import csv
import random
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dataset", default=str(ROOT / "req-dataset" / "dataset"))
    ap.add_argument("--split", choices=["train", "test", "all"], default="test")
    ap.add_argument("--out", default=str(ROOT / "blind"))
    ap.add_argument("--key", default=str(ROOT / "blind_key.csv"))
    ap.add_argument("--seed", type=int, default=None, help="для повторяемого порядка")
    args = ap.parse_args(argv)

    base = Path(args.dataset)
    split = {r["doc_id"]: r["split"] for r in csv.DictReader(open(base / "split.csv", encoding="utf-8-sig"))}
    rows = [r for r in csv.DictReader(open(base / "manifest.csv", encoding="utf-8-sig"))
            if args.split == "all" or split.get(r["doc_id"]) == args.split]
    random.Random(args.seed).shuffle(rows)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    with open(args.key, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["blind_name", "doc_id", "quality", "defects"])
        for i, r in enumerate(rows, 1):
            src = base / r["file"]
            name = f"doc_{i:03d}{src.suffix.lower()}"
            shutil.copyfile(src, out / name)
            w.writerow([name, r["doc_id"], r["quality"], r["defects"]])
    print(f"Скопировано документов: {len(rows)} → {out}. Ключ: {args.key} (не открывайте до конца прогона).")
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    from reqcheck import console

    console.setup()
    sys.exit(main())
