"""Рендер в DOCX (python-docx), PDF (reportlab) и XLSX (openpyxl)."""

from __future__ import annotations

import math
from xml.sax.saxutils import escape

from docx import Document as DocxDocument
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

from .model import El

STYLE = {
    "bank": dict(font="Arial", size=10.5, head="1F3864", pdf_font="Sans", pdf_size=10),
    "ieee": dict(font="Times New Roman", size=12, head="000000", pdf_font="Serif", pdf_size=11),
    "agile": dict(font="Calibri", size=11, head="2E5E4E", pdf_font="Wide", pdf_size=9.8),
}


# ============================================================ DOCX

def _set_font(style_or_run, name, size=None, bold=None, color=None):
    f = style_or_run.font
    f.name = name
    if size:
        f.size = Pt(size)
    if bold is not None:
        f.bold = bold
    if color:
        f.color.rgb = RGBColor.from_string(color)
    rpr = style_or_run.element.get_or_add_rPr() if hasattr(style_or_run.element, "get_or_add_rPr") else None
    if rpr is not None:
        fonts = rpr.find(qn("w:rFonts"))
        if fonts is None:
            fonts = OxmlElement("w:rFonts")
            rpr.append(fonts)
        for attr in ("w:ascii", "w:hAnsi", "w:cs", "w:eastAsia"):
            fonts.set(qn(attr), name)


def _shade(cell, color):
    tcpr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), color)
    tcpr.append(shd)


def _page_field(paragraph):
    run = paragraph.add_run()
    for tag, text in (("begin", None), (None, "PAGE"), ("end", None)):
        if tag:
            el = OxmlElement("w:fldChar")
            el.set(qn("w:fldCharType"), tag)
        else:
            el = OxmlElement("w:instrText")
            el.set(qn("xml:space"), "preserve")
            el.text = text
        run._r.append(el)


def render_docx(blocks: list[dict], path, template: str, doc_title: str, scale: float = 0.0):
    st = dict(STYLE[template])
    st["size"] += scale
    doc = DocxDocument()
    sec = doc.sections[0]
    sec.page_width, sec.page_height = Cm(21), Cm(29.7)
    sec.left_margin, sec.right_margin, sec.top_margin, sec.bottom_margin = Cm(2.5), Cm(1.5), Cm(2), Cm(2)
    width_cm = 21 - 2.5 - 1.5
    normal = doc.styles["Normal"]
    _set_font(normal, st["font"], st["size"])
    normal.paragraph_format.space_after = Pt(4)
    normal.paragraph_format.line_spacing = 1.1
    for lvl, size in ((1, st["size"] + 4), (2, st["size"] + 2), (3, st["size"] + 1)):
        hs = doc.styles[f"Heading {lvl}"]
        _set_font(hs, st["font"], size, True, st["head"])
        hs.paragraph_format.space_before = Pt(12 if lvl == 1 else 8)
        hs.paragraph_format.space_after = Pt(4)
    header = sec.header.paragraphs[0]
    header.text = doc_title
    header.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    for r in header.runs:
        _set_font(r, st["font"], 8, color="7F7F7F")
    footer = sec.footer.paragraphs[0]
    footer.alignment = WD_ALIGN_PARAGRAPH.CENTER
    footer.add_run("Стр. ")
    _page_field(footer)

    tables = 0
    for b in blocks:
        k = b["k"]
        if k == "title":
            p = doc.add_paragraph()
            r = p.add_run(b["text"])
            _set_font(r, st["font"], st["size"] + 8, True, st["head"])
            if b.get("sub"):
                p2 = doc.add_paragraph()
                r2 = p2.add_run(b["sub"])
                _set_font(r2, st["font"], st["size"], False, "595959")
        elif k == "h":
            doc.add_heading(b["text"], level=min(b["level"], 3))
        elif k == "p":
            doc.add_paragraph(b["text"])
        elif k in ("ul", "ol"):
            for i, t in enumerate(b["items"], 1):
                p = doc.add_paragraph()
                p.paragraph_format.left_indent = Cm(0.8)
                p.paragraph_format.first_line_indent = Cm(-0.5)
                p.add_run(("• " if k == "ul" else f"{i}. ") + t)
        elif k == "req":
            p = doc.add_paragraph()
            if b["rid"]:
                r = p.add_run(b["rid"] + ". ")
                r.bold = True
            p.add_run(b["text"])
            if b.get("prio"):
                r = p.add_run(f" (приоритет: {b['prio']})")
                r.italic = True
                r.font.color.rgb = RGBColor.from_string("595959")
        elif k in ("table", "kv"):
            rows = b["rows"]
            headers = b.get("headers")
            if k == "table":
                tables += 1
                cap = doc.add_paragraph()
                rc = cap.add_run(f"Таблица {tables}. {b['caption']}")
                rc.italic = True
                rc.font.size = Pt(st["size"] - 1)
            ncols = len(headers) if headers else 2
            t = doc.add_table(rows=0, cols=ncols)
            t.style = "Table Grid"
            t.alignment = WD_TABLE_ALIGNMENT.CENTER
            widths = b.get("widths") or ([3, 6] if k == "kv" else [1] * ncols)
            total = sum(widths)
            cm = [Cm(width_cm * w / total) for w in widths]
            all_rows = ([headers] if headers else []) + rows
            for ri, row in enumerate(all_rows):
                cells = t.add_row().cells
                for ci in range(ncols):
                    txt = row[ci] if ci < len(row) else ""
                    cell = cells[ci]
                    cell.width = cm[ci]
                    para = cell.paragraphs[0]
                    run = para.add_run(txt)
                    run.font.size = Pt(st["size"] - 1)
                    if (headers and ri == 0) or (k == "kv" and ci == 0):
                        run.bold = True
                        _shade(cell, "D9E2F3" if template != "agile" else "DDEBE4")
            doc.add_paragraph()
        elif k == "code":
            p = doc.add_paragraph()
            lines = b["text"].split("\n")
            for i, line in enumerate(lines):
                r = p.add_run(line)
                _set_font(r, "Courier New", 8.5)
                if i < len(lines) - 1:
                    r.add_break()
    doc.save(str(path))


# ============================================================ PDF

_FONTS_DONE = False


def _fonts():
    global _FONTS_DONE
    if _FONTS_DONE:
        return
    from reportlab.lib.fonts import addMapping
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    base = "/usr/share/fonts/truetype/dejavu/"
    fams = {
        "Sans": ("DejaVuSansCondensed", "DejaVuSansCondensed-Bold", "DejaVuSansCondensed-Oblique", "DejaVuSansCondensed-BoldOblique"),
        "Wide": ("DejaVuSans", "DejaVuSans-Bold", "DejaVuSans-Oblique", "DejaVuSans-BoldOblique"),
        "Serif": ("DejaVuSerifCondensed", "DejaVuSerifCondensed-Bold", "DejaVuSerifCondensed-Italic", "DejaVuSerifCondensed-BoldItalic"),
        "Mono": ("DejaVuSansMono", "DejaVuSansMono-Bold", "DejaVuSansMono-Oblique", "DejaVuSansMono-BoldOblique"),
    }
    for fam, (r, b, i, bi) in fams.items():
        pdfmetrics.registerFont(TTFont(fam, base + r + ".ttf"))
        pdfmetrics.registerFont(TTFont(fam + "-B", base + b + ".ttf"))
        pdfmetrics.registerFont(TTFont(fam + "-I", base + i + ".ttf"))
        pdfmetrics.registerFont(TTFont(fam + "-BI", base + bi + ".ttf"))
        addMapping(fam, 0, 0, fam)
        addMapping(fam, 1, 0, fam + "-B")
        addMapping(fam, 0, 1, fam + "-I")
        addMapping(fam, 1, 1, fam + "-BI")
    _FONTS_DONE = True


def render_pdf(blocks: list[dict], path, template: str, doc_title: str, scale: float = 0.0):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import cm
    from reportlab.platypus import (Paragraph, Preformatted, SimpleDocTemplate, Spacer, Table, TableStyle)

    _fonts()
    st = STYLE[template]
    fam, size = st["pdf_font"], st["pdf_size"] + scale
    head = colors.HexColor("#" + st["head"])
    body = ParagraphStyle("body", fontName=fam, fontSize=size, leading=size * 1.32, spaceAfter=3)
    cell = ParagraphStyle("cell", parent=body, fontSize=size - 1, leading=(size - 1) * 1.25, spaceAfter=0)
    cellb = ParagraphStyle("cellb", parent=cell, fontName=fam + "-B")
    hst = {1: ParagraphStyle("h1", parent=body, fontName=fam + "-B", fontSize=size + 4, leading=(size + 4) * 1.3, textColor=head, spaceBefore=10, spaceAfter=4),
           2: ParagraphStyle("h2", parent=body, fontName=fam + "-B", fontSize=size + 2, leading=(size + 2) * 1.3, textColor=head, spaceBefore=7, spaceAfter=3),
           3: ParagraphStyle("h3", parent=body, fontName=fam + "-B", fontSize=size + 1, leading=(size + 1) * 1.3, textColor=head, spaceBefore=5, spaceAfter=2)}
    title_st = ParagraphStyle("t", parent=body, fontName=fam + "-B", fontSize=size + 9, leading=(size + 9) * 1.25, textColor=head, spaceAfter=4)
    sub_st = ParagraphStyle("s", parent=body, textColor=colors.HexColor("#595959"), spaceAfter=10)
    li = ParagraphStyle("li", parent=body, leftIndent=14, bulletIndent=4)
    cap = ParagraphStyle("cap", parent=body, fontName=fam + "-I", fontSize=size - 1, spaceBefore=4)
    code = ParagraphStyle("code", fontName="Mono", fontSize=size - 2, leading=(size - 2) * 1.25, backColor=colors.HexColor("#F2F2F2"))

    e = lambda t: escape(str(t))
    frame_w = A4[0] - 4 * cm
    story = []
    tables = 0
    for b in blocks:
        k = b["k"]
        if k == "title":
            story.append(Paragraph(e(b["text"]), title_st))
            if b.get("sub"):
                story.append(Paragraph(e(b["sub"]), sub_st))
        elif k == "h":
            story.append(Paragraph(e(b["text"]), hst[min(b["level"], 3)]))
        elif k == "p":
            story.append(Paragraph(e(b["text"]), body))
        elif k in ("ul", "ol"):
            for i, t in enumerate(b["items"], 1):
                story.append(Paragraph(e(t), li, bulletText="•" if k == "ul" else f"{i}."))
        elif k == "req":
            t = (f"<b>{e(b['rid'])}.</b> " if b["rid"] else "") + e(b["text"])
            if b.get("prio"):
                t += f' <i><font color="#595959">(приоритет: {e(b["prio"])})</font></i>'
            story.append(Paragraph(t, body))
        elif k in ("table", "kv"):
            headers = b.get("headers")
            rows = b["rows"]
            if k == "table":
                tables += 1
                story.append(Paragraph(e(f"Таблица {tables}. {b['caption']}"), cap))
            ncols = len(headers) if headers else 2
            widths = b.get("widths") or ([3, 6] if k == "kv" else [1] * ncols)
            total = sum(widths)
            cw = [frame_w * w / total for w in widths]
            data = []
            if headers:
                data.append([Paragraph(e(h), cellb) for h in headers])
            for row in rows:
                data.append([Paragraph(e(row[c]) if c < len(row) else "", cellb if (k == "kv" and c == 0) else cell) for c in range(ncols)])
            tbl = Table(data, colWidths=cw, repeatRows=1 if headers else 0)
            style = [("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#8C8C8C")), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                     ("TOPPADDING", (0, 0), (-1, -1), 2), ("BOTTOMPADDING", (0, 0), (-1, -1), 3)]
            if headers:
                style.append(("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#D9E2F3" if template != "agile" else "#DDEBE4")))
            if k == "kv":
                style.append(("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#EDF1F8")))
            tbl.setStyle(TableStyle(style))
            story += [tbl, Spacer(1, 6)]
        elif k == "code":
            story.append(Preformatted(b["text"], code))
            story.append(Spacer(1, 4))

    def on_page(canvas, docx_):
        canvas.saveState()
        canvas.setFont(fam, 7.5)
        canvas.setFillColor(colors.HexColor("#7F7F7F"))
        canvas.drawRightString(A4[0] - 2 * cm, A4[1] - 1.2 * cm, doc_title[:110])
        canvas.drawCentredString(A4[0] / 2, 1.1 * cm, f"Стр. {docx_.page}")
        canvas.restoreState()

    doc = SimpleDocTemplate(str(path), pagesize=A4, leftMargin=2.2 * cm, rightMargin=1.8 * cm, topMargin=1.8 * cm,
                            bottomMargin=1.8 * cm, title=doc_title, author="Учебный датасет требований")
    doc.build(story, onFirstPage=on_page, onLaterPages=on_page)


# ============================================================ XLSX

def render_xlsx(sheets, path, feature):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    wb.remove(wb.active)
    thin = Side(style="thin", color="A6A6A6")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    head_fill = PatternFill("solid", fgColor="D9E2F3")
    sec_fill = PatternFill("solid", fgColor="EDF1F8")
    wrap = Alignment(wrap_text=True, vertical="top")
    for sh in sheets:
        ws = wb.create_sheet(sh.name[:31])
        for i, w in enumerate(sh.widths, 1):
            ws.column_dimensions[get_column_letter(i)].width = w
        r = 1
        for kind, cells in sh.rows:
            if kind == "blank":
                r += 1
                continue
            lines = 1
            for ci, x in enumerate(cells, 1):
                text = x.text if isinstance(x, El) else str(x)
                c = ws.cell(row=r, column=ci, value=text)
                if isinstance(x, El):
                    x.cell = f"{get_column_letter(ci)}{r}"
                    x.where = f"лист «{sh.name}», ячейка {x.cell}" + (f" ({x.rid})" if x.rid else "")
                width = sh.widths[ci - 1] if ci - 1 < len(sh.widths) else 15
                if kind in ("title", "section") and len(cells) == 1:
                    width = sum(sh.widths)
                lines = max(lines, sum(math.ceil(max(1, len(part)) / max(1.0, width * 1.05)) for part in text.split("\n")))
                if kind == "title":
                    c.font = Font(bold=True, size=14, color="1F3864")
                elif kind == "header":
                    c.font = Font(bold=True)
                    c.fill = head_fill
                    c.border = border
                    c.alignment = wrap
                elif kind == "section":
                    c.font = Font(bold=True, color="1F3864")
                    c.fill = sec_fill
                else:
                    c.alignment = wrap
                    c.border = border
            if kind in ("title", "section") and len(cells) == 1 and len(sh.widths) > 1:
                ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=len(sh.widths))
            ws.row_dimensions[r].height = max(15, 14.5 * lines + 2) if kind != "title" else 24
            r += 1
        ws.page_setup.orientation = "landscape"
        ws.page_setup.paperSize = ws.PAPERSIZE_A4
        ws.sheet_properties.pageSetUpPr.fitToPage = True
        ws.page_setup.fitToWidth = 1
        ws.page_setup.fitToHeight = 0
        ws.print_options.gridLines = False
        ws.oddFooter.center.text = "Стр. &P из &N"
        ws.oddHeader.right.text = feature.title
    wb.properties.title = feature.title
    wb.properties.creator = "Учебный датасет требований"
    wb.save(str(path))
