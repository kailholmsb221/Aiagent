#!/usr/bin/env python3
"""Собирает «зависимые» комплекты документов: один проект в трёх файлах — Word, Excel и PDF.

    python tools/make_examples.py            # пересоздаёт examples/sets/

Комплект clean согласован полностью. В комплект bad заложены расхождения МЕЖДУ файлами и внутри них;
каждое записано в ключ ответов examples/sets/labels/SET-BAD-01.json в том же формате, что и основной датасет.
Проверка агента на комплектах:

    python run.py examples/sets/bad   eval_runs/sets/SET-BAD-01.md
    python run.py examples/sets/clean eval_runs/sets/SET-EXC-01.md
    python tools/score.py --reports eval_runs/sets --labels examples/sets/labels

Нужны пакеты: python-docx, openpyxl, reportlab (и шрифт с кириллицей для PDF).
"""

from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "examples" / "sets"

FONTS = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "C:/Windows/Fonts/arial.ttf",
    "/System/Library/Fonts/Supplemental/Arial.ttf",
    "/Library/Fonts/Arial Unicode.ttf",
]

# значения, которые расходятся в «плохом» комплекте: ключ → (верное, испорченное)
VARIANTS = {
    "fr02": ("не позднее 1 рабочего дня после проведения покупки", "быстро"),
    "kp01_then": ("В копилку зачислено 500 ₸", "В копилку зачислено 1 000 ₸"),
    "x_marketing": (6_500_000, 4_300_000),
    "x_total": (48_500_000, 46_800_000),
    "x_backend": (2, 3),
    "x_team_total": (7, 8),
    "x_start": (dt.date(2026, 9, 1), dt.date(2026, 8, 1)),
    "p_launch": ("Запуск для всех клиентов — 1 марта 2027 года", "Запуск для всех клиентов — апрель 2027 года"),
    "p_limit": ("Лимит кэшбэка в копилку — 15 000 ₸ в месяц", "Лимит кэшбэка в копилку — до 20 000 ₸ в месяц"),
    "p_share": ("Разработка — 31,0 млн ₸, тестирование — 8,0 млн ₸, маркетинг — 6,5 млн ₸, резерв — 3,0 млн ₸",
                "На разработку уходит 80% бюджета, остальное — тестирование, маркетинг и резерв"),
    "p_term": ("Кэшбэк зачисляется в копилку на следующий рабочий день",
               "Кэшбэк зачисляется на бонусный счёт на следующий рабочий день"),
}


def v(key: str, bad: bool):
    return VARIANTS[key][1 if bad else 0]


def make_docx(path: Path, bad: bool) -> None:
    import docx
    d = docx.Document()
    d.add_heading("Проект «Кэшбэк-копилка»: описание и требования", 0)
    t = d.add_table(rows=4, cols=2)
    for i, (k, val) in enumerate([("Версия", "1.0"), ("Дата", "2026-11-20"), ("Владелец продукта", "Сериков Р. М."),
                                  ("Аналитик", "Касымова Г. Р.")]):
        t.cell(i, 0).text, t.cell(i, 1).text = k, val
    d.add_heading("1. Цель", 1)
    d.add_paragraph("Клиент копит кэшбэк на выбранную цель и видит прогресс накопления в мобильном приложении.")
    d.add_heading("2. Сроки и команда", 1)
    d.add_paragraph("Срок проекта — 6 месяцев: с 1 сентября 2026 года по 28 февраля 2027 года.")
    d.add_paragraph("Запуск для всех клиентов — 1 марта 2027 года.")
    d.add_paragraph("Команда проекта — 7 человек.")
    d.add_heading("3. Функциональные требования", 1)
    for line in [
        "ФТ-01. Клиент создаёт цель накопления: название до 40 символов и сумма от 10 000 ₸ до 5 000 000 ₸. (приоритет: Must)",
        f"ФТ-02. Кэшбэк по покупкам зачисляется в копилку {v('fr02', bad)}. (приоритет: Must)",
        "ФТ-03. Лимит кэшбэка, зачисляемого в копилку, — 15 000 ₸ в календарный месяц; сумма сверх лимита не начисляется. (приоритет: Must)",
        "ФТ-04. При достижении цели приложение отправляет push-уведомление не позднее 5 минут после зачисления. (приоритет: Should)",
        "ФТ-05. Клиент выводит деньги из копилки на карту без комиссии; вывод доступен с 06:00 до 23:00 по времени Астаны. (приоритет: Must)",
    ]:
        d.add_paragraph(line)
    d.add_heading("4. Нефункциональные требования", 1)
    d.add_paragraph("НФТ-01. Экран копилки открывается не дольше 2 секунд для 95% запросов при нагрузке 300 запросов в секунду.")
    d.add_heading("5. Бюджет", 1)
    d.add_paragraph("Общий бюджет проекта — 48 500 000 ₸.")
    d.add_paragraph("Из них: разработка — 31 000 000 ₸, тестирование — 8 000 000 ₸, маркетинг — 6 500 000 ₸, резерв — 3 000 000 ₸.")
    d.add_heading("6. Критерии приёмки", 1)
    k = d.add_table(rows=3, cols=5)
    rows = [("ID", "Требование", "Дано", "Когда", "Тогда"),
            ("КП-01", "ФТ-03", "За месяц в копилку начислено 14 500 ₸", "Покупка с кэшбэком 1 000 ₸", v("kp01_then", bad)),
            ("КП-02", "ФТ-05", "В копилке 20 000 ₸, время 23:30 по Астане", "Клиент запрашивает вывод", "Вывод недоступен, показано время работы")]
    for i, row in enumerate(rows):
        for j, val in enumerate(row):
            k.cell(i, j).text = val
    d.save(path)


def make_xlsx(path: Path, bad: bool) -> None:
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Бюджет"
    ws.append(["Статья", "Сумма, ₸"])
    for name, val in [("Разработка", 31_000_000), ("Тестирование", 8_000_000), ("Маркетинг", v("x_marketing", bad)),
                      ("Резерв", 3_000_000), ("Итого", v("x_total", bad))]:
        ws.append([name, val])
    g = wb.create_sheet("График")
    g.append(["Этап", "Начало", "Окончание"])
    for name, a, b in [("Аналитика", v("x_start", bad), dt.date(2026, 9, 30)),
                       ("Разработка", dt.date(2026, 10, 1), dt.date(2027, 1, 15)),
                       ("Тестирование", dt.date(2027, 1, 16), dt.date(2027, 2, 15)),
                       ("Пилот", dt.date(2027, 2, 16), dt.date(2027, 2, 28)),
                       ("Запуск для всех клиентов", dt.date(2027, 3, 1), dt.date(2027, 3, 1))]:
        g.append([name, a, b])
    c = wb.create_sheet("Команда")
    c.append(["Роль", "Человек"])
    for name, n in [("Аналитик", 1), ("Разработчик backend", v("x_backend", bad)), ("Разработчик mobile", 2),
                    ("Тестировщик", 1), ("Менеджер проекта", 1), ("Итого", v("x_team_total", bad))]:
        c.append([name, n])
    for sheet in wb.worksheets:
        sheet.column_dimensions["A"].width = 30
        sheet.column_dimensions["B"].width = 16
        sheet.column_dimensions["C"].width = 16
    wb.save(path)


def make_pdf(path: Path, bad: bool) -> None:
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.pdfgen import canvas
    font = next((f for f in FONTS if Path(f).is_file()), None)
    if font is None:
        sys.exit("Не найден шрифт с кириллицей для PDF. Укажите путь в списке FONTS.")
    pdfmetrics.registerFont(TTFont("Body", font))
    slides = [
        ("«Кэшбэк-копилка»", ["Презентация проекта для комитета по продуктам", "Мобильный банк, розничный бизнес"]),
        ("Ключевые цифры", ["Бюджет проекта — 48,5 млн ₸", "Срок проекта — 6 месяцев", v("p_launch", bad),
                            "Команда проекта — 7 человек"]),
        ("Как это работает", [v("p_limit", bad), v("p_term", bad),
                              "Вывод из копилки на карту — без комиссии, с 06:00 до 23:00 по времени Астаны"]),
        ("Структура бюджета", [v("p_share", bad)]),
    ]
    w, h = landscape(A4)
    c = canvas.Canvas(str(path), pagesize=(w, h))
    c.setTitle("Кэшбэк-копилка — презентация")
    for title, lines in slides:
        c.setFont("Body", 28)
        c.drawString(60, h - 90, title)
        c.setFont("Body", 15)
        y = h - 160
        for line in lines:
            c.drawString(70, y, line)
            y -= 38
        c.showPage()
    c.save()


def labels_bad() -> dict:
    def d(n, typ, crit, sev, quote, frag, related, desc, fix, scope="set"):
        return {"id": f"SET-BAD-01-D{n:02d}", "type": typ, "criterion": crit, "severity": sev, "scope": scope,
                "quote": quote, "fragment": frag, "related": [{"quote": r} for r in related],
                "description": desc, "fix": fix}
    defects = [
        d(1, "contradiction_value", "set_consistent", "critical", "Итого | 46800000", "46800000",
          ["Общий бюджет проекта — 48 500 000 ₸.", "Бюджет проекта — 48,5 млн ₸"],
          "Итог бюджета в Excel (46 800 000 ₸) расходится с Word и презентацией (48 500 000 ₸).",
          "Привести итог в трёх файлах к одному значению."),
        d(2, "contradiction_value", "set_consistent", "critical", "Маркетинг | 4300000", "4300000",
          ["маркетинг — 6 500 000 ₸"],
          "Статья «Маркетинг»: в Excel 4 300 000 ₸, в Word 6 500 000 ₸. Кроме того, сумма статей Excel (46 300 000 ₸) не равна его же итогу (46 800 000 ₸).",
          "Исправить статью и пересчитать итог формулой."),
        d(3, "contradiction_value", "set_consistent", "critical", "Запуск для всех клиентов — апрель 2027 года", "апрель 2027",
          ["Запуск для всех клиентов — 1 марта 2027 года.", "Запуск для всех клиентов | 2027-03-01 | 2027-03-01"],
          "Дата запуска: в презентации апрель 2027, в Word и в графике Excel — 1 марта 2027.",
          "Исправить дату запуска в презентации."),
        d(4, "contradiction_value", "set_consistent", "critical", "Лимит кэшбэка в копилку — до 20 000 ₸ в месяц", "20 000",
          ["ФТ-03. Лимит кэшбэка, зачисляемого в копилку, — 15 000 ₸ в календарный месяц"],
          "Лимит кэшбэка: в презентации до 20 000 ₸, в требовании ФТ-03 — 15 000 ₸.",
          "Привести презентацию в соответствие с ФТ-03 или изменить требование."),
        d(5, "contradiction_acceptance", "set_consistent", "critical", "В копилку зачислено 1 000 ₸", "1 000",
          ["ФТ-03. Лимит кэшбэка, зачисляемого в копилку, — 15 000 ₸ в календарный месяц; сумма сверх лимита не начисляется."],
          "Критерий КП-01 ждёт зачисления 1 000 ₸ при начисленных 14 500 ₸, хотя по ФТ-03 можно зачислить только 500 ₸.",
          "Исправить ожидаемый результат КП-01 на 500 ₸."),
        d(6, "contradiction_value", "set_consistent", "major", "Итого | 8", "8",
          ["Команда проекта — 7 человек."],
          "Состав команды: в Excel 8 человек (3 backend-разработчика), в Word и презентации — 7.",
          "Согласовать состав команды, пересчитать бюджет при необходимости."),
        d(7, "contradiction_value", "set_consistent", "major", "Аналитика | 2026-08-01 | 2026-09-30", "2026-08-01",
          ["Срок проекта — 6 месяцев: с 1 сентября 2026 года по 28 февраля 2027 года."],
          "По графику Excel проект начинается 1 августа и длится 7 месяцев, в Word и презентации — 6 месяцев с 1 сентября.",
          "Согласовать дату начала и срок проекта."),
        d(8, "vague_wording", "unambiguous", "major", "ФТ-02. Кэшбэк по покупкам зачисляется в копилку быстро.", "быстро",
          ["Кэшбэк зачисляется на бонусный счёт на следующий рабочий день"],
          "Срок зачисления задан словом «быстро»: требование нельзя проверить.",
          "Указать срок: не позднее 1 рабочего дня после проведения покупки.", "requirement"),
        d(9, "contradiction_value", "set_consistent", "major", "На разработку уходит 80% бюджета", "80%",
          ["разработка — 31 000 000 ₸", "Разработка | 31000000"],
          "Доля разработки: в презентации 80%, по цифрам Word и Excel — около 64–66%.",
          "Исправить долю в презентации."),
        d(10, "inconsistent_terminology", "conforming", "minor", "Кэшбэк зачисляется на бонусный счёт", "бонусный счёт",
          ["Кэшбэк по покупкам зачисляется в копилку"],
          "Одно понятие названо «копилка» в Word и «бонусный счёт» в презентации.",
          "Использовать один термин во всех документах.", "requirement"),
    ]
    sev = {s: sum(x["severity"] == s for x in defects) for s in ("critical", "major", "minor")}
    return {"doc_id": "SET-BAD-01", "format": "set", "quality": "bad", "quality_ru": "плохой",
            "files": ["tz.docx", "budget.xlsx", "slides.pdf"], "feature": "Кэшбэк-копилка",
            "defects_total": len(defects), "severity_counts": sev, "defects": defects}


def main() -> int:
    for name, bad in (("clean", False), ("bad", True)):
        folder = OUT / name
        folder.mkdir(parents=True, exist_ok=True)
        make_docx(folder / "tz.docx", bad)
        make_xlsx(folder / "budget.xlsx", bad)
        make_pdf(folder / "slides.pdf", bad)
    labels = OUT / "labels"
    labels.mkdir(parents=True, exist_ok=True)
    (labels / "SET-BAD-01.json").write_text(json.dumps(labels_bad(), ensure_ascii=False, indent=2), encoding="utf-8")
    (labels / "SET-EXC-01.json").write_text(json.dumps({
        "doc_id": "SET-EXC-01", "format": "set", "quality": "excellent", "quality_ru": "крутой",
        "files": ["tz.docx", "budget.xlsx", "slides.pdf"], "feature": "Кэшбэк-копилка",
        "defects_total": 0, "severity_counts": {}, "defects": []}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Комплекты собраны в {OUT}")
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    from reqcheck import console

    console.setup()
    sys.exit(main())
