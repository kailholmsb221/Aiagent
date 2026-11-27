"""Привязка цитат к тексту и чтение форматов."""

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from reqcheck.document import Document  # noqa: E402
from reqcheck.loader import LoadError, load_file  # noqa: E402
from reqcheck.rules import apply_rules  # noqa: E402

TEXT = """# Требования

* **Ф-1.** Держатель карты задаёт порог от 1 000 до 1 000 000 ₸ включительно.
* **Ф-2.** Клиент получает push — «Порог достигнут» — в течение минуты.
| Расходы 48 500 ₸ | Провести покупку | Итог 50 000 ₸ и один push |
Производительность должна быть достаточной, при этом недостаточно средств — не ошибка.
"""


@pytest.fixture()
def doc():
    return Document.from_text(TEXT, "t.md")


def test_locate_ignores_markdown_case_quotes_and_dashes(doc):
    a = doc.locate("держатель карты задаёт порог от 1 000 до 1 000 000 ₸")
    assert a and a.line_start == 3 and a.loc == "строка 3"
    b = doc.locate('Клиент получает push - "Порог достигнут"')
    assert b and b.line_start == 4
    c = doc.locate("Провести покупку | Итог 50 000 ₸")
    assert c and c.line_start == 5


def test_locate_strips_line_numbers_and_handles_ellipsis(doc):
    assert doc.locate("[3] Держатель карты задаёт порог").line_start == 3
    assert doc.locate("Держатель карты задаёт порог … включительно").line_start == 3


def test_locate_tolerates_small_distortion_but_rejects_invention(doc):
    near = doc.locate("Держатель карты задаёт порог от 1 000 до 1 000 000 тенге включительно всегда")
    assert near and near.line_start == 3
    assert doc.locate("Система должна поддерживать тёмную тему оформления") is None
    assert doc.locate("") is None and doc.locate("а") is None


def test_locate_uses_hint_for_repeated_text():
    d = Document.from_text("Порог 50 000 ₸\nтекст\nПорог 50 000 ₸\n")
    assert d.locate("Порог 50 000 ₸").line_start == 1
    assert d.locate("Порог 50 000 ₸", hint=3).line_start == 3


def test_vague_word_rule_respects_word_boundaries(doc):
    found = apply_rules(doc, {6})
    vague = [f for f in found if f["rule"] == "L03"]
    assert len(vague) == 1 and "достаточной" in vague[0]["problem"]


def test_docx_xlsx_pdf_loaders(tmp_path):
    docx = pytest.importorskip("docx")
    openpyxl = pytest.importorskip("openpyxl")
    d = docx.Document()
    d.add_heading("Функциональные требования", level=1)
    d.add_paragraph("ФТ-01. Клиент блокирует карту в приложении.")
    t = d.add_table(rows=2, cols=2)
    t.cell(0, 0).text, t.cell(0, 1).text = "Версия", "—"
    t.cell(1, 0).text, t.cell(1, 1).text = "КП-01", "Карта заблокирована за 10 секунд"
    p = tmp_path / "a.docx"
    d.save(p)
    doc = Document.load([p])
    a = doc.locate("Клиент блокирует карту в приложении")
    assert a and "Функциональные требования" in a.loc
    assert "таблица 1, строка 2" in doc.locate("Карта заблокирована за 10 секунд").loc

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Требования"
    ws.append(["ID", "Требование"])
    ws.append(["ФТ-01", "Перевод выполняется не позднее 5 секунд"])
    ws.append(["Итого", 12500000.0])
    x = tmp_path / "b.xlsx"
    wb.save(x)
    xdoc = Document.load([x])
    assert xdoc.locate("Перевод выполняется не позднее 5 секунд").loc == "лист «Требования», ячейка B2"
    assert any("12500000" in l.text and "12500000.0" not in l.text for l in xdoc.lines)

    both = Document.load([p, x])
    assert both.multi and both.locate("Перевод выполняется не позднее 5 секунд").loc.startswith("b.xlsx · ")

    reportlab = pytest.importorskip("reportlab")
    from reportlab.pdfgen import canvas
    pdf = tmp_path / "c.pdf"
    c = canvas.Canvas(str(pdf))
    c.drawString(72, 720, "FR-1 The system shall send a push within 60 seconds.")
    c.showPage()
    c.drawString(72, 720, "FR-2 The limit is between 1000 and 1000000.")
    c.save()
    pdoc = Document.load([pdf])
    assert pdoc.locate("The limit is between 1000 and 1000000").loc == "стр. 2"


def test_loader_errors(tmp_path):
    with pytest.raises(LoadError):
        load_file(tmp_path / "нет.md")
    bad = tmp_path / "a.doc"
    bad.write_bytes(b"x")
    with pytest.raises(LoadError):
        load_file(bad)
    empty = tmp_path / "e.md"
    empty.write_text("  \n", encoding="utf-8")
    with pytest.raises(LoadError):
        load_file(empty)
