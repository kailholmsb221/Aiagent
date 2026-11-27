#!/usr/bin/env python3
"""Запуск агента одной командой:

    python run.py docs/requirements.md reports/report.md
"""

import sys

if sys.version_info < (3, 10):
    sys.exit("Нужен Python 3.10 или новее")

# консоль Windows по умолчанию не в UTF-8 — без этого русский текст и значки не выводятся
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

from reqcheck.cli import main

if __name__ == "__main__":
    sys.exit(main())
