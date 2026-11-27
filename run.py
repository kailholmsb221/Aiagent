#!/usr/bin/env python3
"""Запуск агента одной командой:

    python run.py docs/requirements.md reports/report.md
"""

import sys

if sys.version_info < (3, 10):
    sys.exit("Нужен Python 3.10 или новее")

from reqcheck import console
from reqcheck.cli import main

console.setup()

if __name__ == "__main__":
    sys.exit(main())
