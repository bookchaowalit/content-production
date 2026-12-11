"""Credit notes (ใบลดหนี้, Revenue Code §86/10): what they print, what they check, and the running total per invoice."""

from decimal import Decimal

import pytest
from document_ir import DocumentIR, DocumentRequest, validate_request
from document_production import jobs
from document_production.job_store import JobStore
from document_production.qa import _docx_text, _normalize_text, qa_document
from document_production.recipe import RequestValidationError, build_document_ir
from test_recipe import sample_request
from test_status import pdf_text

ORIGINAL = {
    "original_document_id": "INV-2569-0001",
    "original_issue_date": "2026-12-01",
    "original_amount": "10000.00",
    "reason": "ลูกค้าคืนสินค้าชำรุด 2 ชิ้น",
}


def credit_request(**overrides):
    payload = sample_request(
        template_id="credit-note",
        document_id="CN-2569-0001",
        title="ใบลดหนี้",
        issue_date="2026-12-11",
        line_items=[{"description": "คืนสินค้าชำรุด", "quantity": "2", "unit_price": "1000.00", "tax_rate": "7"}],
        credit_note=dict(ORIGINAL),
    )
    payload.update(overrides)
    return payload


def codes(request) -> list[str]:
    return [issue.code for issue in validate_request(request)]


def test_credit_note_rules():
    assert codes(credit_request()) == []
    assert codes(credit_request(credit_note=None)) == ["credit_note_required"]
    assert codes(sample_request(credit_note=dict(ORIGINAL))) == ["credit_note_not_allowed"]
    assert codes(credit_request(title="ใบแจ้งหนี้")) == ["credit_note_title"]
    assert codes(credit_request(title="Credit Note", locale="en-US")) == []
    assert codes(credit_request(title="Invoice", locale="en-US")) == ["credit_note_title"]
    assert codes(credit_request(credit_note={**ORIGINAL, "original_amount": "0"})) == ["credit_note_original_amount_invalid"]
    assert codes(credit_request(credit_note={**ORIGINAL, "original_issue_date": "2026-12-12"})) == ["original_after_credit_note"]
    assert codes(credit_request(document_id="INV-2569-0001")) == ["credit_note_references_itself"]
    assert codes(credit_request(withholding_tax_rate="3")) == ["withholding_not_for_credit_note"]


def test_other_documents_dump_as_before():
    assert "credit_note" not in DocumentRequest.model_validate(sample_request()).model_dump(mode="json")
    assert "credit_note" not in build_document_ir(sample_request()).model_dump(mode="json")


def test_credit_note_totals_follow_section_86_10():
    ir = build_document_ir(credit_request())
    # Original value, correct value, difference, VAT on the difference, total credited — in that order.
    assert list(ir.derived_totals.items()) == [
        ("original_amount", "10000.00"),
        ("corrected_amount", "8000.00"),
        ("subtotal", "2000.00"),
        ("tax_total", "140.00"),
        ("grand_total", "2140.00"),
    ]
    assert ir.sections[0].heading == "เหตุผลที่ลดหนี้"
    assert ir.sections[0].paragraphs == ["ลูกค้าคืนสินค้าชำรุด 2 ชิ้น"]
    assert ir.sections[1].heading == "รายการที่ลดหนี้"
    assert ir.assumptions["recipe"] == "credit-note-v1"
    assert DocumentIR.model_validate(ir.model_dump(mode="json")).credit_note.original_document_id == "INV-2569-0001"


def test_a_credit_note_cannot_take_off_more_than_the_original():
    request = credit_request(credit_note={**ORIGINAL, "original_amount": "1999.99"})
    with pytest.raises(RequestValidationError) as raised:
        build_document_ir(request)
    assert [issue.code for issue in raised.value.issues] == ["credit_exceeds_original"]
    # Crediting the whole value leaves a correct value of zero.
    assert build_document_ir(credit_request(credit_note={**ORIGINAL, "original_amount": "2000"})).derived_totals["corrected_amount"] == "0.00"


def test_thai_credit_note_prints_every_section_86_10_item(tmp_path):
    result = jobs.run_invoice_job(credit_request(), tmp_path, "cn-1")
    assert result.status == "accepted", result.qa
    docx = _normalize_text(_docx_text(result.manifest_path.parent / "document.docx"))
    for text in (_normalize_text(pdf_text(result)), docx):
        for expected in (
            "ใบลดหนี้",
            "อ้างอิงใบกำกับภาษีเลขที่: INV-2569-0001",
            "ใบกำกับภาษีลงวันที่: 1 ธันวาคม 2569",
            "เหตุผลที่ลดหนี้",
            "ลูกค้าคืนสินค้าชำรุด 2 ชิ้น",
            "มูลค่าตามใบกำกับภาษีเดิม: 10,000.00 บาท",
            "มูลค่าที่ถูกต้อง: 8,000.00 บาท",
            "ผลต่าง (มูลค่าที่ลดลง): 2,000.00 บาท",
            "ภาษีมูลค่าเพิ่มของผลต่าง: 140.00 บาท",
            "รวมลดหนี้ทั้งสิ้น: 2,140.00 บาท",
            "(สองพันหนึ่งร้อยสี่สิบบาทถ้วน)",
        ):
            assert expected in text, expected


def test_english_credit_note(tmp_path):
    result = jobs.run_invoice_job(credit_request(locale="en-US", title="Credit note",
                                                 credit_note={**ORIGINAL, "reason": "Two damaged units returned"}), tmp_path, "cn-en")
    assert result.status == "accepted", result.qa
    text = pdf_text(result)
    for expected in ("Original tax invoice no.: INV-2569-0001", "Original invoice date: 1 December 2026",
                     "Reason for this credit note", "Credited items", "Correct value: 8,000.00 THB", "Total credited: 2,140.00 THB"):
        assert expected in text, expected


def test_credit_notes_against_one_invoice_add_up(tmp_path):
    first = jobs.run_invoice_job(credit_request(), tmp_path, "cn-1")
    assert first.status == "accepted"
    # 2,000 + 7,000 fits in 10,000; another 2,000 does not.
    second = credit_request(document_id="CN-2569-0002",
                            line_items=[{"description": "ส่วนลดหลังขาย", "quantity": "1", "unit_price": "7000", "tax_rate": "7"}])
    assert jobs.run_invoice_job(second, tmp_path, "cn-2").status == "accepted"
    third = jobs.run_invoice_job(credit_request(document_id="CN-2569-0003"), tmp_path, "cn-3")
    assert third.status == "failed"
    assert [issue["code"] for issue in third.qa["issues"]] == ["credit_exceeds_original"]
    # A replay of an accepted credit note is not counted twice.
    assert jobs.run_invoice_job(credit_request(), tmp_path, "cn-1").job_id == first.job_id
    # Voiding a credit note gives its amount back.
    void = jobs.run_invoice_job(credit_request(document_id="CN-2569-0002", status="void", void_reason="ออกผิดยอด",
                                               line_items=second["line_items"]), tmp_path, "void-cn-2")
    assert void.status == "accepted", void.qa
    assert jobs.run_invoice_job(credit_request(document_id="CN-2569-0003"), tmp_path, "cn-3b").status == "accepted"
    # Other invoices keep their own totals.
    other = credit_request(document_id="CN-2569-0004", credit_note={**ORIGINAL, "original_document_id": "INV-2569-0002"})
    assert jobs.run_invoice_job(other, tmp_path, "cn-4").status == "accepted"


def test_a_void_invoice_takes_no_credit_note(tmp_path):
    jobs.run_invoice_job(sample_request(document_id="INV-2569-0001", issue_date="2026-12-01"), tmp_path, "inv")
    jobs.run_invoice_job(sample_request(document_id="INV-2569-0001", issue_date="2026-12-01", status="void", void_reason="ผิด"), tmp_path, "void")
    result = jobs.run_invoice_job(credit_request(), tmp_path, "cn")
    assert result.status == "failed"
    assert [issue["code"] for issue in result.qa["issues"]] == ["original_voided"]


def test_drafts_and_failed_credit_notes_are_not_counted(tmp_path, monkeypatch):
    draft = credit_request(status="draft", line_items=[{"description": "x", "quantity": "1", "unit_price": "9000", "tax_rate": "7"}])
    assert jobs.run_invoice_job(draft, tmp_path, "draft").status == "accepted"

    def broken(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(jobs, "render_document", broken)
    assert jobs.run_invoice_job(credit_request(document_id="CN-X", line_items=draft["line_items"]), tmp_path, "broken").status == "failed"
    monkeypatch.undo()
    store = JobStore(tmp_path)
    assert store.credit_problem(original_document_id="INV-2569-0001", original_amount=Decimal(10000), amount=Decimal(10000), key_hash="k") is None


def test_qa_catches_a_wrong_correct_value(tmp_path):
    result = jobs.run_invoice_job(credit_request(), tmp_path, "cn")
    ir = build_document_ir(credit_request())
    ir.derived_totals["corrected_amount"] = "8000.01"
    qa = qa_document(ir, [], result.manifest_path.parent)
    assert "corrected_amount_mismatch" in [issue["code"] for issue in qa.issues]
