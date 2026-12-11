"""Local DOCX and PDF renderers for normalized document IR."""

from __future__ import annotations

import hashlib
import os
import re
import tempfile
import uuid
from collections.abc import Mapping
from datetime import date
from decimal import Decimal, InvalidOperation
from io import BytesIO
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

from document_ir import ArtifactRef, DocumentImage, DocumentIR
from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.shared import Inches, Mm, Pt, RGBColor
from PIL import Image as PILImage
from PIL import ImageDraw, ImageFont
from pypdf import PdfReader
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.pdfdoc import PDFArray, PDFDictionary, PDFName, PDFString
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfbase.ttfonts import TTFError, TTFont
from reportlab.platypus import (
    Flowable,
    HRFlowable,
    Image,
    KeepTogether,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from .pdf_signing import SigningError, sign_pdf
from .thai_text import baht_text, has_thai, wrap_lines

SUPPORTED_TEMPLATES = frozenset({"invoice@1", "quotation@1", "credit-note@1", "debit-note@1", "proposal@1", "transcript@1", "report@1", "spec-sheet@1"})
PDF_FONT_NAME = "DocumentProductionUnicode"
DOCX_SIDE_MARGIN_INCHES = 1.25
# Font the DOCX "Normal" style names for Latin and complex (Thai) script; the
# Word guide tells the person to set the same one. Headings inherit the Thai face.
DOCX_FONT = "Sarabun"
# One accent colour (deep blue: calm, trustworthy) marks the title, headings,
# table header and the amount due; body text stays dark on white. Contrast:
# white on ACCENT 8.7:1, ACCENT on TINT 7.6:1, MUTED on white 5.4:1 (WCAG AA).
ACCENT_HEX = "1F4E79"
TINT_HEX = "EAF1F8"
RULE_HEX = "C9D3DF"
MUTED_HEX = "5B6B7F"
# Status marks: a draft in grey, a void document in red (7.0:1 on white).
STATUS_HEX = {"draft": "6B7280", "void": "B3261E"}
STATUS_STAMPS = {"th": {"draft": "ร่าง", "void": "ยกเลิก"}, "en": {"draft": "DRAFT", "void": "VOID"}}
_NUMBER_CELL = re.compile(r"-?[\d,]+(?:\.\d+)?%?")

THAI_MONTHS = (
    "มกราคม", "กุมภาพันธ์", "มีนาคม", "เมษายน", "พฤษภาคม", "มิถุนายน",
    "กรกฎาคม", "สิงหาคม", "กันยายน", "ตุลาคม", "พฤศจิกายน", "ธันวาคม",
)
ENGLISH_MONTHS = (
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)
# Names shown for derived_totals keys; an unknown key is shown as it is.
TOTAL_LABELS = {
    "th": {
        "subtotal": "ยอดรวมก่อนภาษี",
        "discount": "ส่วนลด",
        "deposit": "หักเงินมัดจำ",
        "net_before_tax": "ยอดก่อนภาษีมูลค่าเพิ่ม",
        "tax_total": "ภาษีมูลค่าเพิ่ม",
        "grand_total": "ยอดรวมทั้งสิ้น",
        "withholding_tax": "หักภาษี ณ ที่จ่าย",
        "net_payable": "ยอดชำระสุทธิ",
    },
    "en": {
        "subtotal": "Subtotal",
        "discount": "Discount",
        "deposit": "Less deposit",
        "net_before_tax": "Amount before VAT",
        "tax_total": "Tax",
        "grand_total": "Total",
        "withholding_tax": "Withholding tax",
        "net_payable": "Net payable",
    },
}
# Credit notes (§86/10) name every amount after the original tax invoice.
CREDIT_NOTE_LABELS = {
    "th": {
        "original_amount": "มูลค่าตามใบกำกับภาษีเดิม",
        "corrected_amount": "มูลค่าที่ถูกต้อง",
        "subtotal": "ผลต่าง (มูลค่าที่ลดลง)",
        "tax_total": "ภาษีมูลค่าเพิ่มของผลต่าง",
        "grand_total": "รวมลดหนี้ทั้งสิ้น",
    },
    "en": {
        "original_amount": "Original invoice value",
        "corrected_amount": "Correct value",
        "subtotal": "Difference",
        "tax_total": "VAT on the difference",
        "grand_total": "Total credited",
    },
}
# Debit notes (§86/9) the same way.
DEBIT_NOTE_LABELS = {
    "th": {
        "original_amount": "มูลค่าตามใบกำกับภาษีเดิม",
        "corrected_amount": "มูลค่าที่ถูกต้อง",
        "subtotal": "ผลต่าง (มูลค่าที่เพิ่มขึ้น)",
        "tax_total": "ภาษีมูลค่าเพิ่มของผลต่าง",
        "grand_total": "รวมเพิ่มหนี้ทั้งสิ้น",
    },
    "en": {
        "original_amount": "Original invoice value",
        "corrected_amount": "Correct value",
        "subtotal": "Difference",
        "tax_total": "VAT on the difference",
        "grand_total": "Total added",
    },
}
_MONEY_TEXT = re.compile(r"-?\d+\.\d{2}")


class RenderError(RuntimeError):
    """Raised when a deterministic artifact cannot be rendered."""


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def is_thai_locale(locale: str) -> bool:
    return locale.lower().startswith("th")


def display_date(value: date, locale: str) -> str:
    """``2026-12-11`` → ``11 ธันวาคม 2569`` (Buddhist year) for th-* locales, else ``11 December 2026``."""

    if is_thai_locale(locale):
        return f"{value.day} {THAI_MONTHS[value.month - 1]} {value.year + 543}"
    return f"{value.day} {ENGLISH_MONTHS[value.month - 1]} {value.year}"


def display_money(value: str) -> str:
    """``17200.00`` → ``17,200.00``; text that is not a two-decimal amount is returned unchanged."""

    if not _MONEY_TEXT.fullmatch(value):
        return value
    return f"{Decimal(value):,.2f}"


def display_cell(ir: DocumentIR, value: str) -> str:
    """Table cell as shown: amounts get thousands separators in documents with money totals."""

    return display_money(value) if ir.derived_totals else value


def status_stamp(ir: DocumentIR) -> str | None:
    """``ร่าง``/``DRAFT`` or ``ยกเลิก``/``VOID`` marked on every page; ``None`` for an issued document."""

    if ir.status == "issued":
        return None
    return STATUS_STAMPS["th" if is_thai_locale(ir.locale) else "en"][ir.status]


def _status_lines(ir: DocumentIR) -> list[str]:
    if ir.status == "issued":
        return []
    if is_thai_locale(ir.locale):
        if ir.status == "draft":
            return ["สถานะ: ร่าง ยังไม่ใช่ฉบับจริง"]
        return ["สถานะ: ยกเลิกแล้ว", f"เหตุผลที่ยกเลิก: {ir.void_reason}"]
    if ir.status == "draft":
        return ["Status: Draft, not yet issued"]
    return ["Status: Void", f"Reason: {ir.void_reason}"]


def _header_lines(ir: DocumentIR) -> tuple[str, ...]:
    """Customer, document number, issue-date and (for a draft or void document) status lines, in the document language."""

    issued = display_date(ir.issue_date, ir.locale)
    if is_thai_locale(ir.locale):
        lines = [f"ลูกค้า: {ir.customer_name}", f"เลขที่เอกสาร: {ir.document_id}", f"วันที่ออกเอกสาร: {issued}"]
    else:
        lines = [f"Customer: {ir.customer_name}", f"Document no.: {ir.document_id}", f"Issue date: {issued}"]
    return (*lines, *_credit_note_lines(ir), *_status_lines(ir))


def _credit_note_lines(ir: DocumentIR) -> list[str]:
    """The original tax invoice a credit or debit note refers to: its number and date."""

    note = ir.credit_note or ir.debit_note
    if note is None:
        return []
    original = display_date(note.original_issue_date, ir.locale)
    if is_thai_locale(ir.locale):
        return [f"อ้างอิงใบกำกับภาษีเลขที่: {note.original_document_id}", f"ใบกำกับภาษีลงวันที่: {original}"]
    return [f"Original tax invoice no.: {note.original_document_id}", f"Original invoice date: {original}"]


def split_label(line: str) -> tuple[str, str]:
    """``ลูกค้า: บริษัท`` → (``ลูกค้า:``, ``บริษัท``); a line without a label → (``""``, line)."""

    label, separator, value = line.partition(": ")
    return (f"{label}:", value) if separator else ("", line)


def numeric_columns(rows: list[list[str]]) -> set[int]:
    """Columns whose every body cell is a number (quantity, rate, amount): shown right-aligned."""

    if not rows:
        return set()
    width = max(len(row) for row in rows)
    return {index for index in range(width) if all(index < len(row) and _NUMBER_CELL.fullmatch(row[index].strip()) for row in rows)}


def amount_due_index(ir: DocumentIR) -> int:
    """Index in :func:`totals_lines` of the amount to pay (the last money line), shown bold in the accent colour."""

    return len(ir.derived_totals) - 1


def totals_heading(ir: DocumentIR) -> str:
    return "สรุปยอดเงิน" if is_thai_locale(ir.locale) else "Totals"


def totals_lines(ir: DocumentIR) -> list[str]:
    """Totals block lines as rendered, e.g. ``ยอดรวมทั้งสิ้น: 18,404.00 บาท``, then the amount in words."""

    thai = is_thai_locale(ir.locale)
    labels = TOTAL_LABELS["th" if thai else "en"]
    if ir.credit_note is not None:
        labels = {**labels, **CREDIT_NOTE_LABELS["th" if thai else "en"]}
    elif ir.debit_note is not None:
        labels = {**labels, **DEBIT_NOTE_LABELS["th" if thai else "en"]}
    labels = {**labels, **ir.total_labels}
    currency = "บาท" if thai and ir.currency == "THB" else ir.currency
    lines = [f"{labels.get(name, name)}: {display_money(value)} {currency}" for name, value in ir.derived_totals.items()]
    words = amount_in_words_line(ir)
    return [*lines, *([words] if words else [])]


# A section this short is never split across pages: a heading and a few lines
# (such as the sender's contact lines) stay together.
KEEP_TOGETHER_PARAGRAPHS = 8
KEEP_TOGETHER_TABLE_ROWS = 12


def _keep_together(paragraphs: int, table_rows: int, images: int) -> bool:
    return images == 0 and paragraphs <= KEEP_TOGETHER_PARAGRAPHS and table_rows <= KEEP_TOGETHER_TABLE_ROWS


def totals_after_section(ir: DocumentIR) -> int:
    """Index of the section the Totals block follows: the last one with a table (the priced items).

    Without a table it is the last section; ``-1`` means there are no sections.
    """

    with_tables = [index for index, section in enumerate(ir.sections) if section.tables]
    return with_tables[-1] if with_tables else len(ir.sections) - 1


def _column_shares(ir: DocumentIR, columns: int) -> list[int]:
    """Relative column widths: a wide description column, narrow number columns."""

    if ir.template_ref == "spec-sheet@1" and columns == 3:
        return [80, 70, 30]
    return [65, 20, 28, 20, 28]


def _pdf_column_widths(ir: DocumentIR, columns: int) -> list[float]:
    """Column widths scaled to the full text width, so tables share the left and right edges of the text."""

    shares = _column_shares(ir, columns)
    scale = PDF_FRAME_WIDTH / sum(shares)
    return [share * scale for share in shares]


def _set_docx_column_widths(ir: DocumentIR, table: Any, text_width: int) -> None:
    """Fixed widths across the full text width (Word would otherwise share it out evenly)."""

    columns = len(table.columns)
    shares = _column_shares(ir, columns)
    if len(shares) != columns:
        return
    table.autofit = False
    total = 0
    for index, share in enumerate(shares):
        width = int(text_width * share / sum(shares))
        total += width
        table.columns[index].width = width
        for cell in table.columns[index].cells:
            cell.width = width
    table_width = table._tbl.tblPr.find(qn("w:tblW"))
    if table_width is not None:
        table_width.set(qn("w:type"), "dxa")
        table_width.set(qn("w:w"), str(total // 635))  # EMU → twentieths of a point


# Letterhead logo box: 14 mm tall, at most 50 mm wide, aspect ratio kept.
LOGO_HEIGHT_MM = 14.0
LOGO_MAX_WIDTH_MM = 50.0
ISSUER_NAME_PT = 12
ISSUER_LINE_PT = 9
ISSUER_LINE_SPACING = 1.15


def logo_size_mm(path: str) -> tuple[float, float]:
    """Width and height in mm that fit the logo box without distorting it."""

    width, height = ImageReader(path).getSize()
    fitted = LOGO_HEIGHT_MM * width / height
    if fitted <= LOGO_MAX_WIDTH_MM:
        return fitted, LOGO_HEIGHT_MM
    return LOGO_MAX_WIDTH_MM, LOGO_MAX_WIDTH_MM * height / width


def _verified_image(image: DocumentImage) -> str:
    """Re-hash an embedded image right before rendering so a swapped file is never used."""

    path = Path(image.path)
    if not path.is_file() or _sha256(path) != image.content_hash:
        raise RenderError(f"embedded image changed or is missing: {path.name}")
    return str(path)


def _atomic_path(output_dir: Path, filename: str) -> tuple[Path, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    final_path = output_dir / filename
    with tempfile.NamedTemporaryFile(prefix=f".{filename}.", suffix=".tmp", dir=output_dir, delete=False) as handle:
        return Path(handle.name), final_path


def _artifact(path: Path, filename: str, media_type: str, page_count: int | None = None) -> ArtifactRef:
    return ArtifactRef(
        filename=filename,
        media_type=media_type,
        content_hash=_sha256(path),
        byte_size=path.stat().st_size,
        page_count=page_count,
    )


def _footer_label(ir: DocumentIR) -> str:
    """Footer prefix shown before the page number on every page (DOCX and PDF)."""

    return f"{ir.document_id} · หน้า " if ir.locale.lower().startswith("th") else f"{ir.document_id} · Page "


def amount_in_words_line(ir: DocumentIR) -> str | None:
    """``จำนวนเงินตัวอักษร: (…บาทถ้วน)`` (the grand total) for Thai-locale THB documents, else ``None``."""

    grand_total = ir.derived_totals.get("grand_total")
    if ir.currency != "THB" or not ir.locale.lower().startswith("th") or grand_total is None:
        return None
    try:
        amount = Decimal(grand_total)
    except InvalidOperation:
        return None
    if amount < 0:
        return None
    return f"จำนวนเงินตัวอักษร: ({baht_text(amount)})"


def _add_docx_page_footer(document: Any, ir: DocumentIR) -> None:
    """Add ``<document_id> · Page <PAGE field>`` to the DOCX footer (Insert ▸ Page Number in Word)."""

    paragraph = document.sections[0].footer.paragraphs[0]
    paragraph.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    paragraph.add_run(_footer_label(ir))
    run = paragraph.add_run()
    for tag, text in (("begin", None), (None, "PAGE"), ("end", None)):
        if tag is None:
            instruction = OxmlElement("w:instrText")
            instruction.set(qn("xml:space"), "preserve")
            instruction.text = text
            run._r.append(instruction)
        else:
            field = OxmlElement("w:fldChar")
            field.set(qn("w:fldCharType"), tag)
            run._r.append(field)


def _add_docx_status_header(document: Any, ir: DocumentIR) -> None:
    """Print ``ร่าง``/``ยกเลิก`` large at the top right of every page (the page header)."""

    stamp = status_stamp(ir)
    if stamp is None:
        return
    paragraph = document.sections[0].header.paragraphs[0]
    paragraph.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    run = paragraph.add_run(stamp)
    run.bold = True
    run.font.size = Pt(18)
    run.font.color.rgb = RGBColor.from_string(STATUS_HEX[ir.status])


def _set_docx_font(document: Any) -> None:
    normal = document.styles["Normal"]
    normal.font.name = DOCX_FONT
    fonts = normal.element.get_or_add_rPr().get_or_add_rFonts()
    fonts.set(qn("w:cs"), DOCX_FONT)


def _plain_color(element: Any, value: str) -> None:
    """Set a ``w:color`` or border colour and drop any theme colour that would override it."""

    element.set(qn("w:color"), value)
    for name in ("w:themeColor", "w:themeShade", "w:themeTint"):
        if element.get(qn(name)) is not None:
            del element.attrib[qn(name)]


def _set_docx_styles(document: Any) -> None:
    """Title and Heading 1 in the accent colour; the Title rule too."""

    accent = RGBColor.from_string(ACCENT_HEX)
    for name, size in (("Title", 24), ("Heading 1", 14)):
        style = document.styles[name]
        style.font.color.rgb = accent
        style.font.size = Pt(size)
        style.font.bold = True
        if name == "Heading 1":
            style.paragraph_format.space_before = Pt(18)
            style.paragraph_format.space_after = Pt(6)
        for color in style.element.iter(qn("w:color")):
            _plain_color(color, ACCENT_HEX)
        for border in style.element.iter(qn("w:bottom")):
            _plain_color(border, ACCENT_HEX)


# Children of w:pPr / w:tcPr / w:tblPr that must come after the element being
# inserted (OOXML fixes the order; Word rejects files that break it).
_AFTER_PBDR = ("w:shd", "w:tabs", "w:suppressAutoHyphens", "w:kinsoku", "w:wordWrap", "w:overflowPunct", "w:topLinePunct",
               "w:autoSpaceDE", "w:autoSpaceDN", "w:bidi", "w:adjustRightInd", "w:snapToGrid", "w:spacing", "w:ind",
               "w:contextualSpacing", "w:mirrorIndents", "w:suppressOverlap", "w:jc", "w:textDirection", "w:textAlignment",
               "w:textboxTightWrap", "w:outlineLvl", "w:divId", "w:cnfStyle", "w:rPr", "w:sectPr", "w:pPrChange")
_AFTER_TC_SHD = ("w:noWrap", "w:tcMar", "w:textDirection", "w:tcFitText", "w:vAlign", "w:hideMark", "w:headers",
                 "w:cellIns", "w:cellDel", "w:cellMerge", "w:tcPrChange")
_AFTER_TBL_BORDERS = ("w:shd", "w:tblLayout", "w:tblCellMar", "w:tblLook", "w:tblCaption", "w:tblDescription", "w:tblPrChange")


def _shading(fill: str) -> Any:
    shading = OxmlElement("w:shd")
    shading.set(qn("w:val"), "clear")
    shading.set(qn("w:color"), "auto")
    shading.set(qn("w:fill"), fill)
    return shading


def _border(edge: str, value: str = "single", size: int = 4, color: str = RULE_HEX, space: int = 0) -> Any:
    border = OxmlElement(f"w:{edge}")
    border.set(qn("w:val"), value)
    if value != "nil":
        border.set(qn("w:sz"), str(size))
        border.set(qn("w:space"), str(space))
        border.set(qn("w:color"), color)
    return border


def _docx_labelled(document: Any, line: str) -> Any:
    """Header line: the label in the muted colour, the value bold (QA reads them back as one line)."""

    label, value = split_label(line)
    paragraph = document.add_paragraph()
    if label:
        paragraph.add_run(f"{label} ").font.color.rgb = RGBColor.from_string(MUTED_HEX)
    paragraph.add_run(value).bold = True
    return paragraph


def _style_docx_table(table: Any, rows: list[list[str]]) -> None:
    """Accent header row (white bold text, repeated on each page), light horizontal rules, numbers right-aligned."""

    properties = table._tbl.tblPr
    borders = OxmlElement("w:tblBorders")
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        borders.append(_border(edge, "nil" if edge in ("left", "right", "insideV") else "single"))
    existing = properties.find(qn("w:tblBorders"))
    if existing is not None:
        properties.remove(existing)
    properties.insert_element_before(borders, *_AFTER_TBL_BORDERS)
    table.rows[0]._tr.get_or_add_trPr().append(OxmlElement("w:tblHeader"))
    right = numeric_columns(rows)
    for row_index, row in enumerate(table.rows):
        for column, cell in enumerate(row.cells):
            paragraph = cell.paragraphs[0]
            if column in right:
                paragraph.alignment = WD_ALIGN_PARAGRAPH.RIGHT
            if row_index == 0:
                cell._tc.get_or_add_tcPr().insert_element_before(_shading(ACCENT_HEX), *_AFTER_TC_SHD)
                for run in paragraph.runs:
                    run.bold = True
                    run.font.color.rgb = RGBColor.from_string("FFFFFF")


# Space left above each signature line (room for a hand signature).
SIGNATURE_SPACE_MM = 16


def signature_texts(ir: DocumentIR) -> list[tuple[str, str, str]]:
    """Per signer, the lines under the signing line: ``(name)`` (dots when no name), the role, and a date to fill in."""

    thai = is_thai_locale(ir.locale)
    date_line = "วันที่ ......../......../........" if thai else "Date ......../......../........"
    blank = "(" + "." * 36 + ")"
    return [(f"({signature.name})" if signature.name else blank, signature.label, date_line) for signature in ir.signatures]


VML_NS = 'xmlns:v="urn:schemas-microsoft-com:vml" xmlns:o="urn:schemas-microsoft-com:office:office"'
# Word's picture-frame shape type; a signature line is a picture of this type.
VML_PICTURE_SHAPETYPE = (
    '<v:shapetype id="_x0000_t75" coordsize="21600,21600" o:spt="75" o:preferrelative="t" '
    'path="m@4@5l@4@11@9@11@9@5xe" filled="f" stroked="f"><v:stroke joinstyle="miter"/><v:formulas>'
    + "".join(
        f'<v:f eqn="{eqn}"/>'
        for eqn in (
            "if lineDrawn pixelLineWidth 0", "sum @0 1 0", "sum 0 0 @1", "prod @2 1 2", "prod @3 21600 pixelWidth",
            "prod @3 21600 pixelHeight", "sum @0 0 1", "prod @6 1 2", "prod @7 21600 pixelWidth", "sum @8 21600 0",
            "prod @7 21600 pixelHeight", "sum @10 21600 0",
        )
    )
    + '</v:formulas><v:path o:extrusionok="f" gradientshapeok="t" o:connecttype="rect"/>'
    '<o:lock v:ext="edit" aspectratio="t"/></v:shapetype>'
)
# Height of a Word signature line picture; Word's own default is 192 x 96 pt.
SIGNATURE_LINE_HEIGHT_PT = 96
SIGNATURE_LINE_MAX_WIDTH_PT = 192


def _attr(value: str) -> str:
    return escape(value, {'"': "&quot;"})


def _signature_font(size: float) -> Any:
    path = _registered_font_path.get("path") if _font_name() == PDF_FONT_NAME else None
    return ImageFont.truetype(path, size) if path else ImageFont.load_default(size)


def signature_line_png(name: str, label: str, width_pt: float, height_pt: float = SIGNATURE_LINE_HEIGHT_PT) -> bytes:
    """The unsigned picture Word shows for a signature line: an X, the line, then name and role centred under it."""

    scale = 4  # pixels per point, so the picture stays sharp when printed
    width, height = int(width_pt * scale), int(height_pt * scale)
    image = PILImage.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(image)
    margin, line_y = 4 * scale, int(height * 0.58)
    draw.line((margin, line_y, width - margin, line_y), fill="black", width=scale)
    draw.text((margin, line_y - 3 * scale), "X", font=_signature_font(22 * scale), fill="black", anchor="ls")
    top = line_y + 4 * scale
    for value, size, color in ((name, 11, "black"), (label, 10, f"#{MUTED_HEX}")):
        font = _signature_font(size * scale)
        while size > 6 and draw.textlength(value, font=font) > width - 2 * margin:
            size -= 0.5
            font = _signature_font(size * scale)
        draw.text((width / 2, top), value, font=font, fill=color, anchor="ma")
        top += int(size * 1.5 * scale)
    buffer = BytesIO()
    image.save(buffer, "PNG")
    return buffer.getvalue()


def _signature_line_run(document: Any, ir: DocumentIR, number: int, name: str, label: str, width_pt: float) -> Any:
    """A ``w:r`` holding a Word Signature Line (Insert > Text > Signature Line) for one signer."""

    signer = ir.signatures[number - 1]
    picture = signature_line_png(name, label, width_pt)
    relationship, _ = document.part.get_or_add_image(BytesIO(picture))
    # Stable per document and signer, so the same request gives the same DOCX.
    line_id = "{" + str(uuid.uuid5(uuid.NAMESPACE_URL, f"signature-line:{ir.document_id}:{number}")).upper() + "}"
    instructions = "ตรวจเอกสารให้ถูกต้องก่อนลงนาม" if is_thai_locale(ir.locale) else "Check the document before you sign it."
    return parse_xml(
        f'<w:r {nsdecls("w", "r")} {VML_NS}><w:pict>'
        + (VML_PICTURE_SHAPETYPE if number == 1 else "")
        + f'<v:shape id="SignatureLine{number}" o:spid="_x0000_i{1024 + number}" type="#_x0000_t75" '
        f'alt="Microsoft Office Signature Line..." style="width:{width_pt:.0f}pt;height:{SIGNATURE_LINE_HEIGHT_PT}pt">'
        f'<v:imagedata r:id="{relationship}" o:title=""/>'
        '<o:lock v:ext="edit" ungrouping="t" rotation="t" cropping="t" verticies="t" text="t" grouping="t"/>'
        f'<o:signatureline v:ext="edit" id="{line_id}" provid="{{00000000-0000-0000-0000-000000000000}}" '
        f'o:suggestedsigner="{_attr(signer.name or "")}" o:suggestedsigner2="{_attr(signer.label)}" o:suggestedsigneremail="" '
        f'o:signinginstructions="{_attr(instructions)}" signinginstructionsset="t" showsigndate="f" issignatureline="t"/>'
        "</v:shape></w:pict></w:r>"
    )


def _docx_signatures(document: Any, ir: DocumentIR, text_width: int) -> None:
    """A borderless table with one column per signer: a Word Signature Line (line, name, role) and a date to fill in."""

    document.add_paragraph().paragraph_format.keep_with_next = True
    table = document.add_table(rows=1, cols=len(ir.signatures))
    width = int(text_width / len(ir.signatures))
    line_width_pt = min(SIGNATURE_LINE_MAX_WIDTH_PT, width / 12700 - 12)
    for number, (cell, (name, label, date_line)) in enumerate(zip(table.rows[0].cells, signature_texts(ir)), start=1):
        cell.width = width
        line = cell.paragraphs[0]
        line.alignment = WD_ALIGN_PARAGRAPH.CENTER
        line.paragraph_format.keep_with_next = True
        line.paragraph_format.space_after = Pt(0)
        line._p.append(_signature_line_run(document, ir, number, name, label, line_width_pt))
        paragraph = cell.add_paragraph(date_line)
        paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
        paragraph.paragraph_format.space_after = Pt(0)
        for run in paragraph.runs:
            run.font.size = Pt(9)
            run.font.color.rgb = RGBColor.from_string(MUTED_HEX)


class _SignatureField(Flowable):
    """Room to sign above a line, with a PDF signature field (/FT /Sig) over it that Acrobat and other readers can sign."""

    def __init__(self, name: str, tooltip: str, width: float, height: float = SIGNATURE_SPACE_MM * mm) -> None:
        super().__init__()
        self.name = name
        self.tooltip = tooltip
        self.width = width
        self.height = height

    def wrap(self, available_width: float, available_height: float) -> tuple[float, float]:
        return self.width, self.height

    def draw(self) -> None:
        canvas = self.canv
        inset = 6 * mm
        canvas.saveState()
        canvas.setLineWidth(0.6)
        canvas.line(inset, 1.5 * mm, self.width - inset, 1.5 * mm)
        canvas.restoreState()
        x, y = canvas.absolutePosition(inset, 1.5 * mm)
        form = canvas.acroForm
        field = PDFDictionary({
            "FT": PDFName("Sig"),
            "T": PDFString(self.name),
            "TU": PDFString(self.tooltip),
            "P": canvas._doc.thisPageRef(),
            "Rect": PDFArray((x, y, x + self.width - 2 * inset, y + self.height - 2 * mm)),
            "Subtype": PDFName("Widget"),
            "Type": PDFName("Annot"),
            "F": 4,  # print
        })
        canvas._addAnnotation(field)
        form.fields.append(form.getRef(field))


def _docx_amount_due(paragraph: Any) -> None:
    """The amount to pay: bold accent text on the tint, with an accent rule above."""

    for run in paragraph.runs:
        run.bold = True
        run.font.size = Pt(13)
        run.font.color.rgb = RGBColor.from_string(ACCENT_HEX)
    properties = paragraph._p.get_or_add_pPr()
    borders = OxmlElement("w:pBdr")
    borders.append(_border("top", size=8, color=ACCENT_HEX, space=4))
    properties.insert_element_before(borders, *_AFTER_PBDR)
    properties.insert_element_before(_shading(TINT_HEX), *_AFTER_PBDR[1:])


def _docx_letterhead(document: Any, ir: DocumentIR) -> None:
    """Logo, then the issuer's name in bold and its details small and muted, above the title."""

    issuer = ir.issuer
    if issuer is None:
        return
    if issuer.logo is not None:
        path = _verified_image(issuer.logo)
        width, height = logo_size_mm(path)
        document.add_picture(path, width=Mm(width), height=Mm(height))
        document.paragraphs[-1].paragraph_format.space_after = Pt(4)
    name = document.add_paragraph()
    run = name.add_run(issuer.name)
    run.bold = True
    run.font.size = Pt(ISSUER_NAME_PT)
    added = [name]
    for line in issuer.lines:
        paragraph = document.add_paragraph()
        run = paragraph.add_run(line)
        run.font.size = Pt(ISSUER_LINE_PT)
        run.font.color.rgb = RGBColor.from_string(MUTED_HEX)
        added.append(paragraph)
    for paragraph in added:
        paragraph.paragraph_format.space_after = Pt(0)
        # Thai vowels and tone marks need room above and below at small sizes.
        paragraph.paragraph_format.line_spacing = ISSUER_LINE_SPACING
        paragraph.paragraph_format.keep_with_next = True
    added[-1].paragraph_format.space_after = Pt(12)


def _render_docx(ir: DocumentIR, output_dir: Path) -> ArtifactRef:
    temporary, final = _atomic_path(output_dir, "document.docx")
    try:
        document = Document()
        section = document.sections[0]
        # A4 like the PDF (python-docx's default template is US Letter).
        section.page_width = Mm(210)
        section.page_height = Mm(297)
        section.top_margin = Inches(0.7)
        section.bottom_margin = Inches(0.7)
        section.left_margin = section.right_margin = Inches(DOCX_SIDE_MARGIN_INCHES)
        _set_docx_font(document)
        _set_docx_styles(document)
        _add_docx_page_footer(document, ir)
        _add_docx_status_header(document, ir)
        _docx_letterhead(document, ir)
        document.add_heading(ir.title, level=0)
        customer, *details = _header_lines(ir)
        _docx_labelled(document, customer)
        # Buyer details sit under the customer line, small and muted like the letterhead.
        for number, line in enumerate(ir.customer_lines, start=1):
            paragraph = document.add_paragraph()
            run = paragraph.add_run(line)
            run.font.size = Pt(ISSUER_LINE_PT)
            run.font.color.rgb = RGBColor.from_string(MUTED_HEX)
            paragraph.paragraph_format.line_spacing = ISSUER_LINE_SPACING
            paragraph.paragraph_format.space_after = Pt(8 if number == len(ir.customer_lines) else 0)
        for line in details:
            _docx_labelled(document, line)
        # The Totals block follows the priced table; templates without monetary
        # totals (e.g. transcript@1) publish an empty derived_totals mapping.
        totals_at = totals_after_section(ir) if ir.derived_totals else None

        def add_totals() -> None:
            document.add_heading(totals_heading(ir), level=1)
            lines = totals_lines(ir)
            due = amount_due_index(ir)
            for number, line in enumerate(lines, start=1):
                added = document.add_paragraph(line)
                # Right-aligned so every amount ends on the table's right edge.
                added.alignment = WD_ALIGN_PARAGRAPH.RIGHT
                if number - 1 == due:
                    _docx_amount_due(added)
                elif number - 1 > due:
                    for run in added.runs:
                        run.font.size = Pt(9)
                        run.font.color.rgb = RGBColor.from_string(MUTED_HEX)
                if number < len(lines):
                    added.paragraph_format.keep_with_next = True

        if totals_at == -1:
            add_totals()
        for index, item_section in enumerate(ir.sections):
            document.add_heading(item_section.heading, level=1)
            keep = not item_section.tables and _keep_together(len(item_section.paragraphs), 0, len(item_section.images))
            for number, paragraph in enumerate(item_section.paragraphs, start=1):
                added = document.add_paragraph(paragraph)
                if keep and number < len(item_section.paragraphs):
                    added.paragraph_format.keep_with_next = True
            for item_table in item_section.tables:
                table = document.add_table(rows=1, cols=len(item_table.headers))
                table.style = "Table Grid"
                for cell, value in zip(table.rows[0].cells, item_table.headers):
                    cell.text = value
                shown = [[display_cell(ir, value) for value in row.cells] for row in item_table.rows]
                for row in shown:
                    cells = table.add_row().cells
                    for cell, value in zip(cells, row):
                        cell.text = value
                _style_docx_table(table, shown)
                _set_docx_column_widths(ir, table, section.page_width - section.left_margin - section.right_margin)
            for image in item_section.images:
                document.add_picture(_verified_image(image), width=Inches(6.3))
                if image.caption:
                    document.add_paragraph(image.caption)
            if index == totals_at:
                add_totals()
        if ir.signatures:
            _docx_signatures(document, ir, section.page_width - section.left_margin - section.right_margin)
        document.save(str(temporary))
        os.replace(temporary, final)
    except Exception as exc:
        temporary.unlink(missing_ok=True)
        raise RenderError(f"DOCX render failed: {exc}") from exc
    return _artifact(final, "document.docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document")


# Built-in Thai fonts, tried in order when DOCUMENT_PRODUCTION_FONT is unset.
# Each must also cover Latin letters and digits: PDF text QA reads dates and
# totals back, so a Thai-only face (e.g. NotoSansThai) is never a fallback.
PDF_FONT_CANDIDATES = (
    "C:/Windows/Fonts/LeelawUI.ttf",
    "/usr/share/fonts/truetype/tlwg/Garuda.ttf",
    "/usr/share/fonts/truetype/sarabun/Sarabun-Regular.ttf",
    "/usr/share/fonts/truetype/google-fonts/Sarabun-Regular.ttf",
    "/usr/share/fonts/truetype/tlwg/Loma.ttf",
)
# Printable ASCII (Latin letters, digits, punctuation) plus every assigned Thai
# codepoint: consonants, vowels, tone marks, Baht sign and Thai digits.
PDF_REQUIRED_CODEPOINTS = frozenset([*range(0x21, 0x7F), *range(0x0E01, 0x0E3B), *range(0x0E3F, 0x0E5C)])


def _missing_codepoints(char_to_glyph: Mapping[int, int]) -> list[int]:
    # Glyph 0 is .notdef: the cmap lists the codepoint but draws a blank box.
    return sorted(codepoint for codepoint in PDF_REQUIRED_CODEPOINTS if not char_to_glyph.get(codepoint))


def _load_font(path: str) -> TTFont:
    font = TTFont(PDF_FONT_NAME, path)
    missing = _missing_codepoints(font.face.charToGlyph)
    if missing:
        sample = "".join(chr(codepoint) for codepoint in missing[:10])
        raise RenderError(f"PDF font {path} lacks {len(missing)} required glyphs (e.g. {sample!r}); it must cover Latin, digits and Thai")
    return font


def _bold_path(path: str) -> Path | None:
    """``Garuda.ttf`` → ``Garuda-Bold.ttf``, ``Sarabun-Regular.ttf`` → ``Sarabun-Bold.ttf``, if the file exists."""

    source = Path(path)
    stem = source.stem.removesuffix("-Regular")
    candidate = source.with_name(f"{stem}-Bold{source.suffix}")
    return candidate if candidate.exists() else None


def _bold_font_name(font_name: str) -> str:
    """Bold face of the registered PDF font; the regular face when no bold file sits next to it."""

    if font_name == "Helvetica":
        return "Helvetica-Bold"
    if PDF_BOLD_FONT_NAME in pdfmetrics.getRegisteredFontNames():
        return PDF_BOLD_FONT_NAME
    bold = _bold_path(_registered_font_path.get("path", ""))
    if bold is None:
        return font_name
    try:
        font = TTFont(PDF_BOLD_FONT_NAME, str(bold))
    except (TTFError, OSError):
        return font_name
    if _missing_codepoints(font.face.charToGlyph):
        return font_name
    pdfmetrics.registerFont(font)
    return PDF_BOLD_FONT_NAME


# Path of the font registered as PDF_FONT_NAME, so its bold sibling can be found.
_registered_font_path: dict[str, str] = {}
PDF_BOLD_FONT_NAME = "DocumentProductionUnicodeBold"


def _font_name() -> str:
    if PDF_FONT_NAME in pdfmetrics.getRegisteredFontNames():
        return PDF_FONT_NAME
    configured = os.environ.get("DOCUMENT_PRODUCTION_FONT")
    if configured:
        # An explicit font that is missing or incomplete is a deployment error,
        # not something to paper over with a built-in fallback.
        if not Path(configured).exists():
            raise RenderError(f"DOCUMENT_PRODUCTION_FONT {configured} does not exist")
        pdfmetrics.registerFont(_load_font(configured))
        _registered_font_path["path"] = configured
        return PDF_FONT_NAME
    for candidate in PDF_FONT_CANDIDATES:
        if not Path(candidate).exists():
            continue
        try:
            font = _load_font(candidate)
        except (RenderError, TTFError, OSError):
            continue  # unreadable or incomplete; try the next built-in font
        pdfmetrics.registerFont(font)
        _registered_font_path["path"] = candidate
        return PDF_FONT_NAME
    return "Helvetica"


def _pdf_value(value: str, font_name: str) -> str:
    if font_name != "Helvetica":
        return escape(value)
    if any(ord(character) > 255 for character in value):
        raise RenderError("PDF font cannot encode non-Latin text; configure DOCUMENT_PRODUCTION_FONT")
    return escape(value)


# Text width inside the page frame (A4 minus 15 mm margins and the 6 pt frame
# padding each side) and inside a table cell (6 pt cell padding each side).
PDF_FRAME_WIDTH = A4[0] - 30 * mm - 12
PDF_CELL_PADDING = 12


def _pdf_text(value: str, font_name: str, font_size: float, width: float | None) -> str:
    """Escape ``value``; Thai text is broken into lines here so no Thai cluster is split (spec D3)."""

    text = _pdf_value(value, font_name)
    if width is None or font_name == "Helvetica" or not has_thai(value):
        return text
    # A hair under the width: ReportLab must never need to re-wrap a line we made.
    lines = wrap_lines(value, width - 0.5, lambda line: stringWidth(line, font_name, font_size))
    return "<br/>".join(escape(line) for line in lines)


def _render_pdf(ir: DocumentIR, output_dir: Path) -> ArtifactRef:
    temporary, final = _atomic_path(output_dir, "document.pdf")
    try:
        font_name = _font_name()
        bold_name = _bold_font_name(font_name)
        accent = colors.HexColor(f"#{ACCENT_HEX}")
        muted = colors.HexColor(f"#{MUTED_HEX}")
        rule = colors.HexColor(f"#{RULE_HEX}")
        styles = getSampleStyleSheet()
        body = ParagraphStyle("DocumentBody", parent=styles["BodyText"], fontName=font_name, fontSize=10, leading=14, alignment=TA_LEFT)
        body_right = ParagraphStyle("DocumentBodyRight", parent=body, alignment=TA_RIGHT)
        strong = ParagraphStyle("DocumentStrong", parent=body, fontName=bold_name)
        strong_right = ParagraphStyle("DocumentStrongRight", parent=strong, alignment=TA_RIGHT)
        title_style = ParagraphStyle("DocumentTitle", parent=styles["Title"], fontName=bold_name, fontSize=20, leading=28, textColor=accent, alignment=TA_LEFT, spaceAfter=0)
        heading = ParagraphStyle("DocumentHeading", parent=styles["Heading1"], fontName=bold_name, fontSize=13, leading=19, textColor=accent, spaceBefore=0, spaceAfter=3)
        head_cell = ParagraphStyle("DocumentHeadCell", parent=strong, textColor=colors.white)
        head_cell_right = ParagraphStyle("DocumentHeadCellRight", parent=head_cell, alignment=TA_RIGHT)
        amount_due = ParagraphStyle("DocumentAmountDue", parent=strong_right, fontSize=13, leading=19, textColor=accent)
        small_right = ParagraphStyle("DocumentSmallRight", parent=body_right, fontSize=9, leading=13, textColor=muted)
        issuer_name = ParagraphStyle("DocumentIssuerName", parent=strong, fontSize=ISSUER_NAME_PT, leading=17)
        issuer_line = ParagraphStyle("DocumentIssuerLine", parent=body, fontSize=ISSUER_LINE_PT, leading=12.5, textColor=muted)
        frame = PDF_FRAME_WIDTH

        def text(value: str, style: ParagraphStyle, width: float | None = frame) -> Paragraph:
            return Paragraph(_pdf_text(value, style.fontName, style.fontSize, width), style)

        def labelled(line: str, style: ParagraphStyle, width: float) -> Paragraph:
            """``label: value`` with the label in the muted colour; wrapping as for any other text."""

            label, _ = split_label(line)
            markup = _pdf_text(line, style.fontName, style.fontSize, width)
            prefix = escape(label)
            if label and markup.startswith(prefix):
                markup = f'<font color="#{MUTED_HEX}" name="{font_name}">{prefix}</font>{markup[len(prefix):]}'
            return Paragraph(markup, style)

        # Header: title over an accent rule; customer (and buyer details) on the left, number and date on the right.
        half = frame / 2
        customer, *details = _header_lines(ir)
        meta = Table(
            [[
                [labelled(customer, strong, half - PDF_CELL_PADDING), *(text(line, issuer_line, half - PDF_CELL_PADDING) for line in ir.customer_lines)],
                [labelled(line, strong_right, half - PDF_CELL_PADDING) for line in details],
            ]],
            colWidths=[half, half],
        )
        meta.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (0, 0), 0), ("RIGHTPADDING", (-1, 0), (-1, 0), 0)]))
        story: list[Any] = []
        if ir.issuer is not None:
            # Letterhead: logo, then the issuer's name in bold and its details small and muted.
            if ir.issuer.logo is not None:
                path = _verified_image(ir.issuer.logo)
                width, height = logo_size_mm(path)
                story += [Image(path, width=width * mm, height=height * mm, hAlign="LEFT"), Spacer(1, 2 * mm)]
            story.append(text(ir.issuer.name, issuer_name))
            story += [text(line, issuer_line) for line in ir.issuer.lines]
            story.append(Spacer(1, 5 * mm))
        story += [
            text(ir.title, title_style),
            HRFlowable(width="100%", thickness=1.5, color=accent, spaceBefore=1 * mm, spaceAfter=3 * mm),
            meta,
        ]
        totals_at = totals_after_section(ir) if ir.derived_totals else None

        def add_totals() -> None:
            # Right-aligned lines so every amount ends on the table's right edge;
            # the amount to pay is bold accent on the tint with an accent rule above.
            lines = totals_lines(ir)
            due = amount_due_index(ir)
            width = 110 * mm
            rows = []
            for number, line in enumerate(lines):
                style = amount_due if number == due else small_right if number > due else body_right
                rows.append([text(line, style, width - PDF_CELL_PADDING)])
            box = Table(rows, colWidths=[width], hAlign="RIGHT")
            box.setStyle(TableStyle([
                ("LINEABOVE", (0, due), (0, due), 1.2, accent),
                ("BACKGROUND", (0, due), (0, due), colors.HexColor(f"#{TINT_HEX}")),
                ("TOPPADDING", (0, 0), (-1, -1), 1),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 1),
                ("TOPPADDING", (0, due), (0, due), 4),
                ("BOTTOMPADDING", (0, due), (0, due), 4),
                ("RIGHTPADDING", (0, 0), (-1, -1), 6),
            ]))
            story.append(Spacer(1, 5 * mm))
            story.append(KeepTogether([text(totals_heading(ir), heading), box]))

        if totals_at == -1:
            add_totals()
        for index, item_section in enumerate(ir.sections):
            story.append(Spacer(1, 4 * mm))
            start = len(story)
            story.append(text(item_section.heading, heading))
            for paragraph in item_section.paragraphs:
                story.append(text(paragraph, body))
            for item_table in item_section.tables:
                widths = _pdf_column_widths(ir, len(item_table.headers))
                shown = [[display_cell(ir, value) for value in row.cells] for row in item_table.rows]
                right = numeric_columns(shown)

                def cell(index: int, value: str, header: bool = False, widths: list[float] = widths, right: set[int] = right) -> Paragraph:
                    width = widths[index] - PDF_CELL_PADDING if index < len(widths) else None
                    if header:
                        return text(value, head_cell_right if index in right else head_cell, width)
                    return text(value, body_right if index in right else body, width)

                data = [[cell(index, value, header=True) for index, value in enumerate(item_table.headers)]]
                data.extend([[cell(column, value) for column, value in enumerate(row)] for row in shown])
                table = Table(data, repeatRows=1, colWidths=widths, hAlign="LEFT")
                table.setStyle(TableStyle([
                    ("BACKGROUND", (0, 0), (-1, 0), accent),
                    ("LINEBELOW", (0, 1), (-1, -1), 0.5, rule),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("TOPPADDING", (0, 0), (-1, -1), 4),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                ]))
                story.append(Spacer(1, 2 * mm))
                story.append(table)
            for image in item_section.images:
                story.append(Spacer(1, 3 * mm))
                story.append(Image(_verified_image(image), width=170 * mm, height=120 * mm, kind="proportional"))
                if image.caption:
                    story.append(text(image.caption, body))
            rows = sum(len(item_table.rows) + 1 for item_table in item_section.tables)
            if _keep_together(len(item_section.paragraphs), rows, len(item_section.images)):
                story[start:] = [KeepTogether(story[start:])]
            if index == totals_at:
                add_totals()
        if ir.signatures:
            # Signers side by side; the block is never split across pages.
            column = frame / len(ir.signatures)
            centre = ParagraphStyle("DocumentSignature", parent=body, alignment=TA_CENTER)
            centre_small = ParagraphStyle("DocumentSignatureDate", parent=centre, fontSize=9, leading=13, textColor=muted)
            cells = [
                [_SignatureField(f"signature_{number}", label, column - PDF_CELL_PADDING),
                 text(name, centre, column - PDF_CELL_PADDING), text(label, centre, column - PDF_CELL_PADDING),
                 text(date_line, centre_small, column - PDF_CELL_PADDING)]
                for number, (name, label, date_line) in enumerate(signature_texts(ir), start=1)
            ]
            block = Table([cells], colWidths=[column] * len(cells))
            block.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 6), ("RIGHTPADDING", (0, 0), (-1, -1), 6)]))
            story.append(KeepTogether([Spacer(1, 12 * mm), block]))

        document = SimpleDocTemplate(str(temporary), pagesize=A4, rightMargin=15 * mm, leftMargin=15 * mm, topMargin=15 * mm, bottomMargin=15 * mm)
        label = _pdf_value(_footer_label(ir), font_name)
        stamp = status_stamp(ir)

        def footer(canvas: Any, template: Any) -> None:
            canvas.saveState()
            if stamp is not None:
                # A large, faint diagonal stamp under the page content.
                canvas.saveState()
                # Sized so the word spans about 190 mm, whether short (ร่าง) or long (DRAFT).
                size = min(200.0, 100 * 190 * mm / canvas.stringWidth(stamp, bold_name, 100))
                canvas.setFont(bold_name, size)
                canvas.setFillColor(colors.HexColor(f"#{STATUS_HEX[ir.status]}"))
                canvas.setFillAlpha(0.16 if ir.status == "draft" else 0.13)
                canvas.translate(A4[0] / 2, A4[1] / 2)
                canvas.rotate(35)
                canvas.drawCentredString(0, -size / 3, _pdf_value(stamp, bold_name))
                canvas.restoreState()
            canvas.setFont(font_name, 8)
            canvas.setFillColor(muted)
            canvas.drawRightString(A4[0] - 15 * mm, 8 * mm, f"{label}{template.page}")
            canvas.restoreState()

        document.build(story, onFirstPage=footer, onLaterPages=footer)
        signed = temporary.with_name(temporary.name + ".signed")
        for number, signature in enumerate(ir.signatures, start=1):
            if signature.digital:
                font_path = _registered_font_path.get("path") if font_name == PDF_FONT_NAME else None
                sign_pdf(temporary, signed, f"signature_{number}", reason=signature.label, thai=is_thai_locale(ir.locale), font_path=font_path)
                os.replace(signed, temporary)
        os.replace(temporary, final)
    except SigningError as exc:
        temporary.unlink(missing_ok=True)
        temporary.with_name(temporary.name + ".signed").unlink(missing_ok=True)
        raise RenderError(f"PDF signing failed: {exc}") from exc
    except Exception as exc:
        temporary.unlink(missing_ok=True)
        temporary.with_name(temporary.name + ".signed").unlink(missing_ok=True)
        raise RenderError(f"PDF render failed: {exc}") from exc
    page_count = len(PdfReader(str(final)).pages)
    return _artifact(final, "document.pdf", "application/pdf", page_count=page_count)


def render_document(ir: DocumentIR, output_dir: str | Path) -> list[ArtifactRef]:
    """Render the supported IR into local DOCX and PDF artifacts."""

    if ir.template_ref not in SUPPORTED_TEMPLATES:
        raise RenderError(f"template {ir.template_ref!r} is not supported")
    output_path = Path(output_dir)
    return [_render_docx(ir, output_path), _render_pdf(ir, output_path)]
