"""Debit notes (ใบเพิ่มหนี้, Revenue Code §86/9): what they print, what they check, and how they meet credit notes."""

from document_ir import DocumentIR, DocumentRequest, validate_request
from document_production import jobs
from document_production.qa import _docx_text, _normalize_text, qa_document
from document_production.recipe import build_document_ir
from test_credit_note import ORIGINAL, credit_request
from test_recipe import sample_request
from test_status import pdf_text


def debit_request(**overrides):
    payload = sample_request(
        template_id="debit-note",
        document_id="DN-2569-0001",
        title="ใบเพิ่มหนี้",
        issue_date="2026-12-11",
        line_items=[{"description": "ส่งสินค้าเพิ่ม", "quantity": "3", "unit_price": "1000.00", "tax_rate": "7"}],
        debit_note={**ORIGINAL, "reason": "ส่งสินค้าเพิ่ม 3 ชิ้นตามคำสั่งซื้อเพิ่มเติม"},
    )
    payload.update(overrides)
    return payload


def codes(request) -> list[str]:
    return [issue.code for issue in validate_request(request)]


def test_debit_note_rules():
    assert codes(debit_request()) == []
    assert codes(debit_request(debit_note=None)) == ["debit_note_required"]
    assert codes(sample_request(debit_note=dict(ORIGINAL))) == ["debit_note_not_allowed"]
    assert codes(credit_request(debit_note=dict(ORIGINAL))) == ["debit_note_not_allowed"]
    assert codes(debit_request(credit_note=dict(ORIGINAL))) == ["credit_note_not_allowed"]
    assert codes(debit_request(title="ใบลดหนี้")) == ["debit_note_title"]
    assert codes(debit_request(title="Debit Note", locale="en-US")) == []
    assert codes(debit_request(debit_note={**ORIGINAL, "original_amount": "-1"})) == ["debit_note_original_amount_invalid"]
    assert codes(debit_request(debit_note={**ORIGINAL, "original_issue_date": "2026-12-12"})) == ["original_after_debit_note"]
    assert codes(debit_request(document_id="INV-2569-0001")) == ["debit_note_references_itself"]
    assert codes(debit_request(withholding_tax_rate="3")) == ["withholding_not_for_debit_note"]


def test_other_documents_dump_as_before():
    assert "debit_note" not in DocumentRequest.model_validate(credit_request()).model_dump(mode="json")
    assert "debit_note" not in build_document_ir(credit_request()).model_dump(mode="json")


def test_debit_note_totals_follow_section_86_9():
    ir = build_document_ir(debit_request())
    assert list(ir.derived_totals.items()) == [
        ("original_amount", "10000.00"),
        ("corrected_amount", "13000.00"),
        ("subtotal", "3000.00"),
        ("tax_total", "210.00"),
        ("grand_total", "3210.00"),
    ]
    assert [section.heading for section in ir.sections] == ["เหตุผลที่เพิ่มหนี้", "รายการที่เพิ่มหนี้"]
    assert ir.assumptions["recipe"] == "debit-note-v1"
    assert ir.credit_note is None
    assert DocumentIR.model_validate(ir.model_dump(mode="json")).debit_note.original_document_id == "INV-2569-0001"


def test_thai_debit_note_prints_every_section_86_9_item(tmp_path):
    result = jobs.run_invoice_job(debit_request(), tmp_path, "dn-1")
    assert result.status == "accepted", result.qa
    docx = _normalize_text(_docx_text(result.manifest_path.parent / "document.docx"))
    for text in (_normalize_text(pdf_text(result)), docx):
        for expected in (
            "ใบเพิ่มหนี้",
            "อ้างอิงใบกำกับภาษีเลขที่: INV-2569-0001",
            "ใบกำกับภาษีลงวันที่: 1 ธันวาคม 2569",
            "เหตุผลที่เพิ่มหนี้",
            "ส่งสินค้าเพิ่ม 3 ชิ้นตามคำสั่งซื้อเพิ่มเติม",
            "มูลค่าตามใบกำกับภาษีเดิม: 10,000.00 บาท",
            "มูลค่าที่ถูกต้อง: 13,000.00 บาท",
            "ผลต่าง (มูลค่าที่เพิ่มขึ้น): 3,000.00 บาท",
            "ภาษีมูลค่าเพิ่มของผลต่าง: 210.00 บาท",
            "รวมเพิ่มหนี้ทั้งสิ้น: 3,210.00 บาท",
            "(สามพันสองร้อยสิบบาทถ้วน)",
        ):
            assert expected in text, expected


def test_english_debit_note(tmp_path):
    result = jobs.run_invoice_job(debit_request(locale="en-US", title="Debit note",
                                                debit_note={**ORIGINAL, "reason": "Three extra units delivered"}), tmp_path, "dn-en")
    assert result.status == "accepted", result.qa
    text = _normalize_text(pdf_text(result))
    for expected in ("Original tax invoice no.: INV-2569-0001", "Reason for this debit note", "Added items",
                     "Correct value: 13,000.00 THB", "Total added: 3,210.00 THB"):
        assert expected in text, expected


def test_a_debit_note_raises_what_credit_notes_may_take_off(tmp_path):
    # 10,000 original: a 10,000 credit fits, another 2,000 does not ...
    full = [{"description": "คืนทั้งหมด", "quantity": "1", "unit_price": "10000", "tax_rate": "7"}]
    assert jobs.run_invoice_job(credit_request(line_items=full), tmp_path, "cn-1").status == "accepted"
    more = credit_request(document_id="CN-2569-0002")
    assert [issue["code"] for issue in jobs.run_invoice_job(more, tmp_path, "cn-2").qa["issues"]] == ["credit_exceeds_original"]
    # ... until a 3,000 debit note raises the invoice.
    assert jobs.run_invoice_job(debit_request(), tmp_path, "dn-1").status == "accepted"
    assert jobs.run_invoice_job(more, tmp_path, "cn-2b").status == "accepted"
    # A voided debit note gives that room back.
    void = jobs.run_invoice_job(debit_request(status="void", void_reason="ออกผิด"), tmp_path, "void-dn")
    assert void.status == "accepted", void.qa
    third = jobs.run_invoice_job(credit_request(document_id="CN-2569-0003",
                                                line_items=[{"description": "x", "quantity": "1", "unit_price": "1", "tax_rate": "7"}]), tmp_path, "cn-3")
    assert [issue["code"] for issue in third.qa["issues"]] == ["credit_exceeds_original"]


def test_a_void_invoice_takes_no_debit_note(tmp_path):
    jobs.run_invoice_job(sample_request(document_id="INV-2569-0001", issue_date="2026-12-01"), tmp_path, "inv")
    jobs.run_invoice_job(sample_request(document_id="INV-2569-0001", issue_date="2026-12-01", status="void", void_reason="ผิด"), tmp_path, "void")
    result = jobs.run_invoice_job(debit_request(), tmp_path, "dn")
    assert result.status == "failed"
    assert result.qa["issues"][0]["code"] == "original_voided"


def test_qa_checks_the_correct_value_goes_up(tmp_path):
    result = jobs.run_invoice_job(debit_request(), tmp_path, "dn")
    ir = build_document_ir(debit_request())
    assert "corrected_amount_mismatch" not in [issue["code"] for issue in qa_document(ir, [], result.manifest_path.parent).issues]
    ir.derived_totals["corrected_amount"] = "7000.00"
    assert "corrected_amount_mismatch" in [issue["code"] for issue in qa_document(ir, [], result.manifest_path.parent).issues]
