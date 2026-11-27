"""Командная строка: аргументы, .env, диалог с автором, коды выхода.

Коды выхода: 0 — отчёт готов, 2 — проблема с входным файлом или аргументами, 3 — проблема с LLM.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .config import Settings, load_env
from .llm import LLMError, LLMFatal
from .loader import SUPPORTED, LoadError

INPUT_ONLY = {".pdf", ".docx", ".xlsx", ".xlsm", ".csv", ".json", ".yaml", ".yml"}


def _expand(paths: list[str]) -> list[Path]:
    out: list[Path] = []
    for raw in paths:
        p = Path(raw)
        if p.is_dir():
            files = sorted(f for f in p.rglob("*") if f.is_file() and f.suffix.lower() in SUPPORTED
                           and not f.name.startswith(("~$", ".")))
            if not files:
                raise LoadError(f"В папке {p} нет поддерживаемых документов")
            out.extend(files)
        else:
            out.append(p)
    return out


def _ask_author(result) -> None:
    """Интерактивный режим: агент задаёт уточняющие вопросы в терминале и записывает ответы."""
    qs = [q for q in result.questions if q.priority == "blocking"] or result.questions
    qs = qs[:8]
    print("\nАгент просит уточнить у автора ТЗ. Введите ответ и нажмите Enter; пустая строка — пропустить, "
          "«стоп» — закончить.\n")
    for q in qs:
        print(f"{q.qid} [{q.priority}] {q.text}")
        if q.anchor:
            print(f"   Место: «{q.anchor.quote[:160]}» — {q.anchor.loc}")
        for i, o in enumerate(q.options):
            print(f"   {i + 1}) {o}")
        try:
            ans = input("   Ответ: ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if ans.lower() in ("стоп", "stop", "q"):
            break
        if ans.isdigit() and 1 <= int(ans) <= len(q.options):
            ans = q.options[int(ans) - 1]
        q.answer = ans
        print()


def main(argv: list[str] | None = None) -> int:
    load_env()
    ap = argparse.ArgumentParser(
        prog="run.py",
        description="ИИ-агент проверки требований: читает документ, проверяет по ISO/IEC/IEEE 29148 и IEEE 830, пишет отчёт.",
        epilog="Примеры:\n  python run.py docs/requirements.md reports/report.md\n"
               "  python run.py tz.docx budget.xlsx slides.pdf reports/set.md   (комплект документов)\n"
               "  python run.py docs/requirements.md reports/report.md --interactive",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument("paths", nargs="*", help="документ(ы) с требованиями или папка, последним — путь к отчёту (.md)")
    ap.add_argument("--mode", choices=["full", "fast"], help="full — все проверки (по умолчанию), fast — без экспертов и критика")
    ap.add_argument("--interactive", action="store_true", help="агент задаёт уточняющие вопросы в терминале и переписывает формулировки по ответам")
    ap.add_argument("--cache", action="store_true", help="брать ответы модели из .reqcheck_cache/ (для отладки отчёта)")
    ap.add_argument("--provider", help="gemini | openai | anthropic | ollama | local")
    ap.add_argument("--model", help="имя модели (иначе из .env)")
    ap.add_argument("--batch-size", type=int, help="сколько требований проверять одним запросом (по умолчанию 6)")
    ap.add_argument("--concurrency", type=int, help="сколько запросов к модели выполнять одновременно")
    ap.add_argument("--check-llm", action="store_true", help="только проверить связь с моделью и выйти")
    ap.add_argument("--no-color", action="store_true", help="без цвета в терминале")
    args = ap.parse_args(argv)

    import os
    if args.provider:
        os.environ["LLM_PROVIDER"] = args.provider
    settings = Settings.from_env()
    if args.model:
        settings.model = args.model
    if args.mode:
        settings.mode = args.mode
    if args.cache:
        settings.cache = True
    if args.batch_size:
        settings.batch_size = max(1, args.batch_size)
    if args.concurrency:
        settings.concurrency = max(1, args.concurrency)

    from . import pipeline, report

    if args.check_llm:
        try:
            label = pipeline.check_llm(settings)
        except LLMError as e:
            print(f"Модель недоступна: {e}", file=sys.stderr)
            return 3
        print(f"Связь с моделью есть: {label}")
        return 0

    if len(args.paths) < 2:
        ap.print_usage(sys.stderr)
        print("Нужно указать документ с требованиями и путь к отчёту: python run.py docs/requirements.md reports/report.md",
              file=sys.stderr)
        return 2
    report_path = Path(args.paths[-1])
    if report_path.suffix.lower() in INPUT_ONLY or report_path.is_dir():
        print(f"Последним аргументом укажите путь к файлу отчёта (.md), а не «{report_path}».", file=sys.stderr)
        return 2
    try:
        inputs = _expand(args.paths[:-1])
        result = pipeline.run(inputs, report_path, settings, ask=_ask_author if args.interactive else None)
    except LoadError as e:
        print(f"Проблема с входным файлом: {e}", file=sys.stderr)
        return 2
    except LLMError as e:
        print(f"Проблема с LLM: {e}", file=sys.stderr)
        return 3
    color = not args.no_color and sys.stdout.isatty() and os.environ.get("NO_COLOR") is None
    print(report.terminal_summary(result, report_path, color))
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
