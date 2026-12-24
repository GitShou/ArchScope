"""Offline Office and PDF writers. Text never becomes an Excel formula, link or markup."""

import math
import os
from functools import lru_cache
from io import BytesIO
from pathlib import Path
from textwrap import wrap

from .design_data import NOTE, Document

INK = "12314A"
TEAL = "04756F"
PALE = "ECF7F6"
GREY = "63798B"
FONT = "Yu Gothic"


def spreadsheet(data: Document) -> bytes:
    from xlsxwriter import Workbook

    out = BytesIO()
    with Workbook(
        out,
        {
            "in_memory": True,
            "strings_to_formulas": False,
            "strings_to_urls": False,
            "strings_to_numbers": False,
        },
    ) as book:
        title = book.add_format(
            {
                "bg_color": "#" + INK,
                "font_color": "white",
                "bold": True,
                "font_size": 14,
                "valign": "vcenter",
            }
        )
        header = book.add_format(
            {"bg_color": "#" + TEAL, "font_color": "white", "bold": True, "valign": "vcenter"}
        )
        styles = [
            book.add_format(
                {"text_wrap": True, "valign": "vcenter", "font_color": "#" + INK, "bg_color": bg}
            )
            for bg in ["#FFFFFF", "#" + PALE]
        ]
        for tab, columns, rows in data.tables():
            sheet = book.add_worksheet(tab)
            sheet.set_paper(8 if data.paper == "A3" else 9)
            sheet.set_landscape()
            sheet.fit_to_pages(1, 0)
            sheet.hide_gridlines(2)
            sheet.set_footer("&LArchScope    " + data.caption + "&R&P / &N")
            sheet.repeat_rows(0, 2)
            sheet.set_tab_color("#" + TEAL)
            last = len(columns) - 1
            sheet.merge_range(
                0,
                0,
                0,
                last,
                f"  ArchScope     /     {tab}     {len(rows)} 件     /     {data.caption}",
                title,
            )
            sheet.set_row(0, 32)
            sheet.merge_range(
                1,
                0,
                1,
                last,
                NOTE
                if tab != "設定差分一覧" or data.level == "local"
                else "共有用には設定差分の値を含めません。",
                styles[1],
            )
            sheet.set_row(1, 26)
            sheet.write_row(2, 0, columns, header)
            sheet.set_row(2, 23)
            sheet.freeze_panes(3, 2)
            sheet.autofilter(2, 0, max(3, len(rows) + 2), last)
            for i, column in enumerate(columns):
                sheet.set_column(i, i, 16 if column.endswith("ID") else 32)
            for j, row in enumerate(rows, 3):
                sheet.write_row(j, 0, row, styles[j % 2])
    return out.getvalue()


def positions(d, w, h):
    # Scale the user's positions uniformly. Preserve node order even for shared aliases.
    x0 = min(n.x for n in d.nodes)
    y0 = min(n.y for n in d.nodes)
    dx = max(n.x for n in d.nodes) - x0
    dy = max(n.y for n in d.nodes) - y0
    scale = min(w / (dx + 196), h / (dy + 76), w / 590, h / 260)
    width, height = scale * 176, scale * 62
    return {
        n.id: (
            (w - dx * scale) / 2 + (n.x - x0) * scale,
            (h - dy * scale) / 2 + (n.y - y0) * scale,
            width,
            height,
        )
        for n in d.nodes
    }


def routes(d, boxes):
    for e in d.edges:
        x, y, w, h = boxes[e.source]
        a, b, _, _ = boxes[e.to]
        if (x, y) == (a, b):
            continue
        t = min(0.48, 1 / max(abs(2 * (x - a) / w), abs(2 * (y - b) / h)))
        yield (x + (a - x) * t, y + (b - y) * t, a + (x - a) * t, b + (y - b) * t, e)


def short(s, n):
    return s if len(s) <= n else s[: n - 1] + "…"


def slides(data: Document) -> bytes:
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.enum.dml import MSO_LINE_DASH_STYLE
    from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
    from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
    from pptx.oxml.xmlchemy import OxmlElement
    from pptx.util import Pt

    pres = Presentation()
    width, height = (1191, 842) if data.paper == "A3" else (842, 595)
    pres.slide_width, pres.slide_height = Pt(width), Pt(height)
    col = RGBColor.from_string
    for i, d in enumerate(data.diagrams, 1):
        slide = pres.slides.add_slide(pres.slide_layouts[6])

        def card(x, y, w, h, text, bg, fg, size, center=False, slide=slide):
            shape = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Pt(x), Pt(y), Pt(w), Pt(h))
            shape.fill.solid()
            shape.fill.fore_color.rgb = col(bg)
            shape.line.fill.background()
            frame = shape.text_frame
            frame.margin_top = frame.margin_bottom = Pt(0)
            frame.margin_left = frame.margin_right = Pt(0 if center else 12)
            frame.vertical_anchor = MSO_ANCHOR.MIDDLE
            frame.word_wrap = False
            frame.auto_size = None
            shape.text = text
            for p in frame.paragraphs:
                p.alignment = PP_ALIGN.CENTER if center else PP_ALIGN.LEFT
                p.font.name = FONT
                p.font.bold = True
                p.font.size = Pt(size)
                p.font.color.rgb = col(fg)
            return shape

        card(
            0,
            0,
            width,
            55,
            f"ArchScope    /    {i:02}    {short(d.heading, 49)}",
            INK,
            "FFFFFF",
            14,
        )
        card(
            0,
            height - 36,
            width,
            36,
            data.caption + "    /    破線は条件付き・推定    /    " + NOTE,
            PALE,
            INK,
            8,
        )
        boxes = positions(d, width - 52, height - 113)
        for x, y, a, b, e in routes(d, boxes):
            line = slide.shapes.add_connector(
                MSO_CONNECTOR.STRAIGHT, Pt(26 + x), Pt(66 + y), Pt(26 + a), Pt(66 + b)
            )
            line.name = e.label + " / " + e.kind
            line.line.width = Pt(1)
            line.line.color.rgb = col(GREY)
            if e.conditional or e.inferred:
                line.line.dash_style = MSO_LINE_DASH_STYLE.DASH
            end = OxmlElement("a:tailEnd")
            end.set("type", "triangle")
            line.line._get_or_add_ln().append(end)
        for n in d.nodes:
            x, y, w, h = boxes[n.id]
            node = card(
                x - w / 2 + 26,
                y - h / 2 + 66,
                w,
                h,
                short(n.name, 13) + "\n" + short(n.id + "  " + n.type.split("::")[-1], 15),
                TEAL,
                "FFFFFF",
                max(1, min(14, w / 16)),
                True,
            )
            node.name = n.id + "  " + n.name
        slide.notes_slide.notes_text_frame.text = "\n".join(
            [f"{n.id}  {n.name}  {n.type}" for n in d.nodes]
            + [f"{e.source} → {e.to}   {e.label}   {e.kind}" for e in d.edges]
        )
    out = BytesIO()
    pres.save(out)
    return out.getvalue()


@lru_cache
def font():
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont
    from reportlab.pdfbase.ttfonts import TTFont

    for path in (
        Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts/meiryo.ttc",
        Path("/usr/share/fonts/opentype/ipafont-gothic/ipag.ttf"),
    ):
        if path.is_file():
            pdfmetrics.registerFont(TTFont("ArchScopeJP", str(path), subfontIndex=0))
            return "ArchScopeJP"
    name = "HeiseiKakuGo-W5"
    pdfmetrics.registerFont(UnicodeCIDFont(name))
    return name


def report(data: Document) -> bytes:
    from reportlab.lib.colors import HexColor
    from reportlab.lib.pagesizes import A3, A4, landscape
    from reportlab.pdfgen.canvas import Canvas

    out = BytesIO()
    w, h = landscape(A3 if data.paper == "A3" else A4)
    c = Canvas(out, pagesize=(w, h))
    c.setTitle("ArchScope")

    def color(code):
        return HexColor("#" + code)

    def box(x, y, width, height, fill):
        c.setFillColor(color(fill))
        c.rect(x, h - y - height, width, height, stroke=0, fill=1)

    def label(x, y, s, size=10, fg=INK, center=False):
        c.setFillColor(color(fg))
        c.setFont(font(), size)
        (c.drawCentredString if center else c.drawString)(x, h - y, s.replace("\n", " "))

    def page(title):
        box(0, 0, w, 49, INK)
        label(24, 31, "ArchScope    /    " + short(title, 48), 15, "FFFFFF")
        label(24, h - 16, data.caption + "    /    破線は条件付き・推定    /    " + NOTE, 8)
        label(w - 54, h - 16, str(c.getPageNumber()), 9)

    for i, d in enumerate(data.diagrams, 1):
        page(f"{i:02}   {d.heading}")
        boxes = positions(d, w - 56, h - 112)
        c.setStrokeColor(color(GREY))
        for x, y, a, b, e in routes(d, boxes):
            c.setDash([4, 3] if e.conditional or e.inferred else [])
            c.line(28 + x, h - 68 - y, 28 + a, h - 68 - b)
            c.setDash([])
            angle = math.atan2(b - y, a - x)
            for side in (-0.45, 0.45):
                c.line(
                    28 + a,
                    h - 68 - b,
                    28 + a - 6 * math.cos(angle + side),
                    h - 68 - b + 6 * math.sin(angle + side),
                )
        for n in d.nodes:
            x, y, bw, bh = boxes[n.id]
            size = min(15, bw / 15)
            box(28 + x - bw / 2, 68 + y - bh / 2, bw, bh, TEAL)
            label(28 + x, 68 + y - size * 0.2, short(n.name, 13), size, "FFFFFF", True)
            label(
                28 + x,
                68 + y + 1.3 * size,
                short(n.id + "  " + n.type.split("::")[-1], 20),
                size * 0.69,
                "FFFFFF",
                True,
            )
        c.showPage()
    for tab, columns, rows in data.tables():
        if not rows:
            continue
        step = (w - 48) / len(columns)
        top = h
        for j, row in enumerate(rows):
            cells = [
                wrap(s, max(4, int((step - 10) / 8)), replace_whitespace=True) or [""] for s in row
            ]
            while any(cells):
                if top + 23 > h - 32:
                    if top != h:
                        c.showPage()
                    page(tab)
                    box(24, 64, w - 48, 23, TEAL)
                    for i, col in enumerate(columns):
                        label(29 + step * i, 79, col, 9, "FFFFFF")
                    top = 87
                chunk = min(max(map(len, cells)), max(1, int((h - 40 - top) / 11)))
                box(24, top, w - 48, chunk * 11 + 8, PALE if j % 2 == 0 else "FFFFFF")
                for i, lines in enumerate(cells):
                    for k, line in enumerate(lines[:chunk]):
                        label(29 + step * i, top + 13 + k * 11, line, 8)
                    del lines[:chunk]
                top += chunk * 11 + 8
        c.showPage()
    c.save()
    return out.getvalue()


def word(data: Document) -> bytes:
    from docx import Document as File
    from docx.enum.section import WD_ORIENT
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Mm, Pt, RGBColor

    doc = File()
    page = doc.sections[0]
    page.orientation = WD_ORIENT.LANDSCAPE
    width, height = (420, 297) if data.paper == "A3" else (297, 210)
    page.page_width, page.page_height = Mm(width), Mm(height)
    page.left_margin = page.right_margin = page.top_margin = page.bottom_margin = Mm(18)
    page.header.paragraphs[0].text = "ARCHSCOPE     /     " + data.caption
    page.footer.paragraphs[0].text = NOTE
    normal = doc.styles["Normal"]
    normal.font.name = FONT
    normal.font.size = Pt(10)
    normal.font.color.rgb = RGBColor.from_string(INK)
    normal.element.get_or_add_rPr().rFonts.set(qn("w:eastAsia"), FONT)
    doc.add_heading("基本設計書", 0)
    doc.add_paragraph(
        f"対象は選択した構成図 {len(data.diagrams)} 枚です。同じリソースが複数の図に登場する場合は図ごとに記載します。"
    )
    doc.add_paragraph(NOTE + " 推定・条件付きの接続は根拠と成立条件を確認してください。")
    for i, d in enumerate(data.diagrams, 1):
        doc.add_heading(f"{i:02}    {d.heading}", 1)
        doc.add_paragraph("構成要素    " + "   /   ".join(dict.fromkeys(n.type for n in d.nodes)))
        doc.add_paragraph(
            f"条件付き {sum(e.conditional for e in d.edges)} 件　推定 {sum(e.inferred for e in d.edges)} 件"
        )
    for title, cols, rows in data.tables():
        doc.add_page_break()
        doc.add_heading(title, 1)
        if not rows:
            doc.add_paragraph(
                "共有用では設定値を省略します。"
                if data.level != "local" and title.startswith("設定")
                else "選択範囲に該当する記録がありません。"
            )
            continue
        table = doc.add_table(rows=1, cols=len(cols))
        table.style = "Light Shading Accent 1"
        table.rows[0]._tr.get_or_add_trPr().append(OxmlElement("w:tblHeader"))
        for cell, s in zip(table.rows[0].cells, cols, strict=True):
            cell.text = s
        for row in rows:
            for cell, s in zip(table.add_row().cells, row, strict=True):
                cell.text = s
    out = BytesIO()
    doc.save(out)
    return out.getvalue()
