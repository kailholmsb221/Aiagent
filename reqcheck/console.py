"""Консоль Windows по умолчанию не в UTF-8: без этого русский текст и значки не выводятся."""

import sys


def setup() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
