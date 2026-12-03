#!/usr/bin/env python3
"""Build the Sudoo.sh for Odoo PDF manuals from the Markdown files in docs/.

Run from the repository root:  python3 docs/tools/make_pdfs.py [name ...]
Needs: reportlab, arabic-reshaper, python-bidi, and the DejaVu Sans and Noto Naskh Arabic fonts
(Debian: fonts-dejavu-core fonts-noto-core). See docs/tools/README.md.
"""

import os
import re
import sys

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    BaseDocTemplate,
    Frame,
    Image,
    KeepTogether,
    PageBreak,
    PageTemplate,
    Paragraph,
    Preformatted,
    Spacer,
    Table,
    TableStyle,
)

_P = Paragraph


class Paragraph(_P):
    """English text goes straight to ReportLab. Arabic is broken into lines here, and every line is reshaped and
    reordered on its own, because ReportLab does not do right-to-left layout."""

    def __init__(self, text, style, bulletText=None, **kw):
        self._logical = text if style.wordWrap == "RTL" and isinstance(text, str) and not kw else None
        self._style = style
        self._plain = ParagraphStyle(style.name + "_ltr", parent=style, wordWrap="LTR")
        if self._logical is None:
            super().__init__(text, style, bulletText=bulletText, **kw)
        else:
            super().__init__("", style)

    def wrap(self, availWidth, availHeight):
        if self._logical is not None:
            st = self._style
            width = availWidth - st.leftIndent - st.rightIndent - 2
            lines = ar_lines(self._logical, st.fontName, st.fontSize, width)
            _P.__init__(self, "<br/>".join(lines), self._plain)
        return super().wrap(availWidth, availHeight)


def esc(value):
    """Escape the characters ReportLab markup treats as tags or entities."""
    return value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def has_latin(word):
    """True when the word holds a Latin letter or a digit."""
    return re.search(r"[A-Za-z0-9]", word) is not None


def run_width(visual, arabic_font, size):
    total = 0
    for piece in re.split(rf"({LAT}*[A-Za-z0-9\u00b7\u2026\u2190-\u2192\u2022]{LAT}*)", visual):
        font = (
            "Body-Bold"
            if arabic_font.endswith("Bold") and re.search(r"[A-Za-z0-9]", piece)
            else ("Body" if re.search(r"[A-Za-z0-9\u00b7\u2026\u2190-\u2192\u2022]", piece) else arabic_font)
        )
        total += pdfmetrics.stringWidth(piece, font, size)
    return total


def ar_lines(text, font, size, width):
    words, lines, cur = text.split(), [], []
    for w in words:
        trial = " ".join([*cur, w])
        if cur and run_width(shape(trial), font, size) > width:
            lines.append(" ".join(cur))
            cur = [w]
        else:
            cur.append(w)
    if cur:
        lines.append(" ".join(cur))
    bold = font.endswith("Bold")
    return [latin(esc(shape(line)), bold) for line in lines]


DOCS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
IMAGES = os.path.join(DOCS, "images", "clickthrough")
FONT_DIRS = [
    "/usr/share/fonts/truetype/dejavu",
    "/usr/share/fonts/truetype/noto",
    "/usr/share/fonts/noto",
]
PURPLE = colors.HexColor("#714B67")
GREY = colors.HexColor("#555555")

# name: (markdown file, output pdf, title, language)
JOBS = {
    "user-en": (
        "USER_MANUAL.md",
        "Sudoo.sh_for_Odoo_User_Manual_EN.pdf",
        "User Manual",
        "en",
    ),
    "user-ar": (
        "USER_MANUAL_AR_FULL.md",
        "Sudoo.sh_for_Odoo_User_Manual_AR_draft.pdf",
        "دليل المستخدم",
        "ar",
    ),
    "overview": (
        "TECHNICAL_OVERVIEW.md",
        "Sudoo.sh_for_Odoo_Technical_Overview.pdf",
        "Technical Overview",
        "en",
    ),
    "checklist": (
        "COMPLETENESS.md",
        "Sudoo.sh_for_Odoo_Completeness_Checklist.pdf",
        "Completeness Checklist",
        "en",
    ),
}


def find_font(name):
    for folder in FONT_DIRS:
        for root, _dirs, files in os.walk(folder):
            if name in files:
                return os.path.join(root, name)
    raise SystemExit("font not found: " + name)


def register_fonts():
    for key, file in (
        ("Body", "DejaVuSans.ttf"),
        ("Body-Bold", "DejaVuSans-Bold.ttf"),
        ("Body-Italic", "DejaVuSans-Oblique.ttf"),
        ("Mono", "DejaVuSansMono.ttf"),
        ("Arabic", "NotoNaskhArabic-Regular.ttf"),
        ("Arabic-Bold", "NotoNaskhArabic-Bold.ttf"),
    ):
        pdfmetrics.registerFont(TTFont(key, find_font(file)))
    pdfmetrics.registerFontFamily(
        "Body",
        normal="Body",
        bold="Body-Bold",
        italic="Body-Italic",
        boldItalic="Body-Bold",
    )
    pdfmetrics.registerFontFamily(
        "Arabic",
        normal="Arabic",
        bold="Arabic-Bold",
        italic="Arabic",
        boldItalic="Arabic-Bold",
    )


def shape(text):
    """Arabic needs joining and right-to-left order, which ReportLab does not do by itself."""
    import arabic_reshaper
    from bidi.algorithm import get_display

    return get_display(arabic_reshaper.reshape(text), base_dir="R")


def latin(markup, bold=False):
    """The Arabic font has no Latin letters: switch to DejaVu for runs that hold Latin letters or digits."""
    face = "Body-Bold" if bold else "Body"
    markup = re.sub(r"[()\[\]]", lambda m: f'<font name="{face}">{m.group(0)}</font>', markup)
    return re.sub(
        LAT + r"*[A-Za-z0-9\u00b7\u2026\u2190-\u2192\u2022]" + LAT + "*",
        lambda m: f'<font name="{face}">{m.group(0)}</font>',
        markup,
    )


LAT = r"[\x20-\x7e\xa0\u00b7\u2026\u2190-\u2192\u2022]"


def shape_run(value):
    """Shape word by word (ReportLab lays the words out right to left); words with Latin letters stay together."""
    words, out = value.split(" "), []
    k = 0
    while k < len(words):
        w = words[k]
        if has_latin(w):
            while k + 1 < len(words) and has_latin(words[k + 1]):
                k += 1
                w += "\xa0" + words[k]
            out.append(w if not re.search(r"[\u0600-\u06ff]", w) else shape(w))
        else:
            out.append(shape(w) if w else w)
        k += 1
    return " ".join(out)


def inline(text, ar):
    text = re.sub(r"</?sub>", "", text)
    """Markdown inline to ReportLab markup: bold, italic, code, links."""
    out, pos = [], 0
    for m in re.finditer(
        r"`([^`]+)`|\*\*(.+?)\*\*|(?<![\w*])_(.+?)_(?![\w*])|\[([^\]]+)\]\(([^)]+)\)",
        text,
    ):
        out.append(("t", text[pos : m.start()]))
        if m.group(1) is not None:
            out.append(("c", m.group(1)))
        elif m.group(2) is not None:
            out.append(("b", m.group(2)))
        elif m.group(3) is not None:
            out.append(("i", m.group(3)))
        else:
            out.append(("t", m.group(4)))
        pos = m.end()
    out.append(("t", text[pos:]))
    if ar:
        return "".join(v for _k, v in out)
    parts = []
    for kind, value in out:
        if not value:
            continue
        if ar:
            value = shape_run(value)
        value = esc(value)
        if ar and kind in "tbi":
            value = latin(value, kind == "b")
        parts.append(
            {
                "t": value,
                "c": f'<font name="Mono" size="8.5">{value}</font>',
                "b": f"<b>{value}</b>",
                "i": f"<i>{value}</i>",
            }[kind]
        )
    return "".join(parts)


def styles(ar):
    body, bold = ("Arabic", "Arabic-Bold") if ar else ("Body", "Body-Bold")
    align = TA_RIGHT if ar else TA_LEFT
    kw = {"wordWrap": "RTL"} if ar else {}
    s = {
        "p": ParagraphStyle(
            "p",
            fontName=body,
            fontSize=9.5,
            leading=14,
            alignment=align,
            spaceAfter=5,
            **kw,
        ),
        "h1": ParagraphStyle(
            "h1",
            fontName=bold,
            fontSize=20,
            leading=25,
            textColor=PURPLE,
            alignment=align,
            spaceAfter=8,
            **kw,
        ),
        "h2": ParagraphStyle(
            "h2",
            fontName=bold,
            fontSize=15,
            leading=19,
            textColor=PURPLE,
            alignment=align,
            spaceBefore=12,
            spaceAfter=5,
            keepWithNext=1,
            **kw,
        ),
        "h3": ParagraphStyle(
            "h3",
            fontName=bold,
            fontSize=11.5,
            leading=15,
            alignment=align,
            spaceBefore=8,
            spaceAfter=3,
            keepWithNext=1,
            **kw,
        ),
        "cell": ParagraphStyle("cell", fontName=body, fontSize=8.3, leading=11, alignment=align, **kw),
        "head": ParagraphStyle("head", fontName=bold, fontSize=8.3, leading=11, alignment=align, **kw),
        "cap": ParagraphStyle(
            "cap",
            fontName=body,
            fontSize=8,
            leading=10.5,
            textColor=GREY,
            alignment=align,
            spaceAfter=8,
            **kw,
        ),
        "quote": ParagraphStyle(
            "quote",
            fontName=body,
            fontSize=9,
            leading=13,
            textColor=GREY,
            alignment=align,
            leftIndent=0 if ar else 8,
            rightIndent=8 if ar else 0,
            spaceAfter=6,
            **kw,
        ),
    }
    return s


def table(rows, st, ar, width):
    head, body = rows[0], rows[1:]
    ncol = len(head)
    data = [[Paragraph(inline(c, ar), st["head"]) for c in head]] + [
        [Paragraph(inline(c, ar), st["cell"]) for c in (r + [""] * ncol)[:ncol]] for r in body
    ]
    if ar:
        data = [list(reversed(r)) for r in data]
    longest = [max(len(re.sub(r"[`*_]", "", (r + [""] * ncol)[i])) for r in rows) for i in range(ncol)]
    weights = [min(max(v, 13), 60) for v in longest]
    if ar:
        weights.reverse()
    total = sum(weights)
    t = Table(data, colWidths=[width * w / total for w in weights], repeatRows=1)
    t.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#EFE7EC")),
                ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#CCCCCC")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("TOPPADDING", (0, 0), (-1, -1), 3),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
            ]
        )
    )
    return t


def image(path, alt, width, ar):
    name = os.path.basename(path)
    for candidate in (
        os.path.join(IMAGES, name),
        os.path.normpath(os.path.join(DOCS, path)),
    ):
        if os.path.exists(candidate):
            from reportlab.lib.utils import ImageReader

            w, h = ImageReader(candidate).getSize()
            scale = min(width / w, 150 * mm / h)
            return Image(candidate, w * scale, h * scale)
    return None


def build(md_path, pdf_path, title, lang):
    ar = lang == "ar"
    st = styles(ar)
    with open(md_path, encoding="utf-8") as handle:
        lines = handle.read().split("\n")
    width = A4[0] - 36 * mm
    story, i, para, in_toc = [], 0, [], False
    first_h1 = True
    cover_title = title

    def flush():
        if para:
            story.append(Paragraph(inline(" ".join(para), ar), st["p"]))
            para.clear()

    while i < len(lines):
        line = lines[i]
        s = line.strip()
        if s.startswith("<div") or s.startswith("</div"):
            i += 1
            continue
        if s.startswith("```"):
            flush()
            block = []
            i += 1
            while i < len(lines) and not lines[i].strip().startswith("```"):
                block.append(lines[i])
                i += 1
            story.append(
                Preformatted(
                    "\n".join(block),
                    ParagraphStyle(
                        "code",
                        fontName="Mono",
                        fontSize=8,
                        leading=10.5,
                        backColor=colors.HexColor("#F4F4F4"),
                        spaceAfter=6,
                    ),
                )
            )
            i += 1
            continue
        if s == "---":
            flush()
            from reportlab.platypus import HRFlowable

            story.append(
                HRFlowable(
                    width="100%",
                    color=colors.HexColor("#CCCCCC"),
                    spaceBefore=6,
                    spaceAfter=6,
                )
            )
            i += 1
            continue
        m = re.match(r"(#{1,3}) (.*)", s)
        if m:
            flush()
            level = len(m.group(1))
            text = m.group(2)
            in_toc = text.strip().lower() in ("contents", "المحتويات")
            if level == 1 and first_h1:
                first_h1 = False
            elif (
                level == 2
                and re.match(r"\d+\.", text)
                and len(story) > 12
                and cover_title in ("User Manual", "دليل المستخدم")
            ):
                story.append(PageBreak())
            story.append(Paragraph(inline(text, ar), st[f"h{level}"]))
            i += 1
            continue
        if in_toc:  # the contents list is rebuilt from the headings by the reader's bookmarks; keep it as a plain list
            pass
        if s.startswith("!["):
            flush()
            m = re.match(r"!\[(.*?)\]\((.*?)\)", s)
            img = image(m.group(2), m.group(1), width, ar) if m else None
            if img is not None:
                story.append(KeepTogether([img, Spacer(1, 3)]))
            i += 1
            continue
        if s.startswith("|"):
            flush()
            rows = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                cells = [c.strip() for c in lines[i].strip().strip("|").split("|")]
                if not all(re.fullmatch(r":?-{2,}:?", c) for c in cells):
                    rows.append(cells)
                i += 1
            story.append(table(rows, st, ar, width))
            story.append(Spacer(1, 6))
            continue
        if s.startswith(">"):
            flush()
            q = []
            while i < len(lines) and lines[i].strip().startswith(">"):
                q.append(lines[i].strip().lstrip(">").strip())
                i += 1
            story.append(Paragraph(inline(" ".join(q), ar), st["quote"]))
            continue
        m = re.match(r"(\s*)([-*]|\d+\.) (.*)", line)
        if m:
            flush()
            marker = m.group(2)
            text = m.group(3)
            i += 1
            while (
                i < len(lines)
                and lines[i].startswith("  ")
                and lines[i].strip()
                and not re.match(r"\s*([-*]|\d+\.) ", lines[i])
            ):
                text += " " + lines[i].strip()
                i += 1
            bullet = "\u2022" if marker in "-*" else marker
            indent = 8 + 8 * (len(m.group(1)) // 2)
            style = ParagraphStyle(
                "li",
                parent=st["p"],
                leftIndent=0 if ar else indent + 8,
                rightIndent=indent + 8 if ar else 0,
                bulletIndent=0 if ar else indent,
                spaceAfter=2,
            )
            story.append(
                Paragraph(inline(text, ar), style, bulletText=None if ar else bullet)
                if not ar
                else Paragraph(bullet + " " + inline(text, ar), style)
            )
            continue
        if not s:
            flush()
        else:
            para.append(s)
        i += 1
    flush()

    def furniture(canvas, doc):
        canvas.saveState()
        canvas.setFont("Arabic" if ar else "Body", 7.5)
        canvas.setFillColor(GREY)
        label = "Sudoo.sh for Odoo · " + cover_title
        foot = "Proprietary software of Sudoo.sh · Screens show sample data"
        x = A4[0] - 18 * mm if ar else 18 * mm
        if ar:
            fst = ParagraphStyle("f", fontName="Arabic", fontSize=7.5, textColor=GREY, alignment=TA_RIGHT)
            for y, txt in (
                (A4[1] - 12 * mm, "Sudoo.sh for Odoo · " + cover_title),
                (10 * mm + 8, "برمجيات Sudoo.sh الخاصة · الصور من بيانات تجريبية"),
            ):
                p = _P(latin(shape(txt).replace("&", "&amp;")), fst)
                p.wrap(width, 20)
                p.drawOn(canvas, 18 * mm, y - 8)
        else:
            canvas.drawString(x, A4[1] - 12 * mm, label)
            canvas.drawString(x, 10 * mm, foot)
        canvas.drawString(A4[0] - 30 * mm if not ar else 18 * mm, 10 * mm, f"{doc.page}")
        canvas.restoreState()

    doc = BaseDocTemplate(
        pdf_path,
        pagesize=A4,
        leftMargin=18 * mm,
        rightMargin=18 * mm,
        topMargin=20 * mm,
        bottomMargin=18 * mm,
        title=title,
        author="Sudoo.sh",
    )
    doc.addPageTemplates(
        [
            PageTemplate(
                id="main",
                frames=[Frame(18 * mm, 18 * mm, width, A4[1] - 38 * mm, id="f")],
                onPage=furniture,
            )
        ]
    )
    doc.build(story)


def main():
    register_fonts()
    wanted = sys.argv[1:] or list(JOBS)
    for name in wanted:
        md, pdf, title, lang = JOBS[name]
        md_path = os.path.join(DOCS, md)
        if not os.path.exists(md_path):
            print("skipped", name, "(missing", md + ")")
            continue
        build(md_path, os.path.join(DOCS, pdf), title, lang)
        print("wrote", pdf)


if __name__ == "__main__":
    main()
