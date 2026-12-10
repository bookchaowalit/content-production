"""Document look: accent colour, labelled header, styled table, right-aligned totals with the amount due."""

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from test_recipe import sample_request

from document_production.recipe import build_document_ir
from document_production.renderers import (
    ACCENT_HEX,
    TINT_HEX,
    _header_lines,
    amount_due_index,
    numeric_columns,
    render_document,
    split_label,
    totals_lines,
)

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def test_split_label_keeps_values_with_colons():
    assert split_label("ลูกค้า: บริษัท ก: สาขา 1") == ("ลูกค้า:", "บริษัท ก: สาขา 1")
    assert split_label("ไม่มีป้าย") == ("", "ไม่มีป้าย")


def test_numeric_columns_are_those_where_every_cell_is_a_number():
    rows = [["บริการวางระบบ", "1", "15,000.00", "7", "15,000.00"], ["ค่าบำรุง 3 เดือน", "3", "2,500.00", "7%", "-7,500.00"]]
    assert numeric_columns(rows) == {1, 2, 3, 4}
    assert numeric_columns([]) == set()


def test_header_shows_the_document_number():
    ir = build_document_ir(sample_request(locale="th-TH"))
    assert _header_lines(ir)[1] == f"เลขที่เอกสาร: {ir.document_id}"


def test_amount_due_is_the_last_money_line():
    ir = build_document_ir(sample_request(locale="th-TH", currency="THB"))
    lines = totals_lines(ir)
    assert lines[amount_due_index(ir)].startswith("ยอดรวมทั้งสิ้น: ")
    assert lines[-1].startswith("จำนวนเงินตัวอักษร: ")


def test_docx_table_header_totals_and_title_use_the_accent(tmp_path):
    ir = build_document_ir(sample_request(locale="th-TH", currency="THB"))
    render_document(ir, tmp_path)
    document = Document(str(tmp_path / "document.docx"))

    table = document.tables[0]
    header_fill = {cell._tc.find(f"{W}tcPr/{W}shd").get(qn("w:fill")) for cell in table.rows[0].cells}
    assert header_fill == {ACCENT_HEX}
    assert table._tbl.tblPr.find(f"{W}tblLayout").get(qn("w:type")) == "fixed"
    assert table.rows[0]._tr.find(f"{W}trPr/{W}tblHeader") is not None
    assert all(table.rows[1].cells[index].paragraphs[0].alignment == WD_ALIGN_PARAGRAPH.RIGHT for index in (1, 2, 3, 4))
    assert table.rows[1].cells[0].paragraphs[0].alignment != WD_ALIGN_PARAGRAPH.RIGHT

    lines = totals_lines(ir)
    paragraphs = {paragraph.text: paragraph for paragraph in document.paragraphs}
    due = paragraphs[lines[amount_due_index(ir)]]
    assert due.alignment == WD_ALIGN_PARAGRAPH.RIGHT
    assert all(run.bold for run in due.runs)
    assert due._p.find(f"{W}pPr/{W}shd").get(qn("w:fill")) == TINT_HEX
    # OOXML order inside w:pPr: pBdr before shd before jc.
    order = [child.tag.removeprefix(W) for child in due._p.pPr]
    assert order.index("pBdr") < order.index("shd") < order.index("jc")
    assert document.styles["Title"].font.color.rgb == document.styles["Heading 1"].font.color.rgb
    assert str(document.styles["Title"].font.color.rgb) == ACCENT_HEX
