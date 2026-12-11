"""Discounts and deposits: taken off the item total before VAT, printed in both files, checked by QA."""

import pytest
from document_ir import DocumentIR, DocumentRequest, validate_request
from document_production import jobs
from document_production.qa import _docx_text, _normalize_text, qa_document
from document_production.recipe import RequestValidationError, build_document_ir
from test_credit_note import credit_request
from test_recipe import sample_request
from test_status import pdf_text

ITEMS = [
    {"description": "ออกแบบเว็บไซต์", "quantity": "1", "unit_price": "20000.00", "tax_rate": "7"},
    {"description": "ดูแลระบบรายเดือน", "quantity": "2", "unit_price": "2500.00", "tax_rate": "7"},
]


def codes(request) -> list[str]:
    return [issue.code for issue in validate_request(request)]


def test_discount_and_deposit_rules():
    assert codes(sample_request(discount={"amount": "100"})) == []
    assert codes(sample_request(discount={"percent": "10"})) == []
    assert codes(sample_request(template_id="quotation", discount={"percent": "5"})) == []
    assert codes(sample_request(deposit={"amount": "5", "reference": "RC-0001"})) == []
    assert codes(sample_request(discount={})) == ["discount_amount_or_percent"]
    assert codes(sample_request(discount={"amount": "1", "percent": "1"})) == ["discount_amount_or_percent"]
    assert codes(sample_request(discount={"amount": "0"})) == ["discount_out_of_range"]
    assert codes(sample_request(discount={"percent": "101"})) == ["discount_out_of_range"]
    assert codes(sample_request(deposit={"amount": "-1"})) == ["deposit_out_of_range"]
    assert codes(sample_request(template_id="quotation", deposit={"amount": "5"})) == ["deposit_not_allowed"]
    assert codes(credit_request(discount={"amount": "5"})) == ["discount_not_allowed"]
    mixed = [{"description": "a", "quantity": "1", "unit_price": "10", "tax_rate": "7"},
             {"description": "b", "quantity": "1", "unit_price": "10", "tax_rate": "0"}]
    assert codes(sample_request(line_items=mixed, discount={"amount": "1"})) == ["deductions_need_one_tax_rate"]
    assert codes(sample_request(line_items=mixed)) == []


def test_documents_without_them_dump_and_total_as_before():
    request = DocumentRequest.model_validate(sample_request())
    assert "discount" not in request.model_dump(mode="json") and "deposit" not in request.model_dump(mode="json")
    ir = build_document_ir(sample_request())
    assert "total_labels" not in ir.model_dump(mode="json")
    assert ir.derived_totals == {"subtotal": "20.00", "tax_total": "1.40", "grand_total": "21.40"}


def test_vat_is_on_what_is_left_after_discount_and_deposit():
    ir = build_document_ir(sample_request(line_items=ITEMS, locale="th-TH", discount={"percent": "10"},
                                          deposit={"amount": "5000", "reference": "RC-2569-0003"}, withholding_tax_rate="3"))
    assert list(ir.derived_totals.items()) == [
        ("subtotal", "25000.00"),
        ("discount", "2500.00"),
        ("deposit", "5000.00"),
        ("net_before_tax", "17500.00"),
        ("tax_total", "1225.00"),
        ("grand_total", "18725.00"),
        # Withholding is on the amount before VAT after the deductions too.
        ("withholding_tax", "525.00"),
        ("net_payable", "18200.00"),
    ]
    assert ir.total_labels == {"subtotal": "รวมเงิน", "discount": "ส่วนลด 10%", "deposit": "หักเงินมัดจำ (RC-2569-0003)"}
    assert DocumentIR.model_validate(ir.model_dump(mode="json")).total_labels == ir.total_labels


def test_a_fixed_discount_rounds_vat_once():
    ir = build_document_ir(sample_request(line_items=ITEMS, discount={"amount": "333.33"}))
    assert ir.derived_totals["net_before_tax"] == "24666.67"
    assert ir.derived_totals["tax_total"] == "1726.67"
    assert ir.derived_totals["grand_total"] == "26393.34"
    assert "discount" not in ir.total_labels


def test_deductions_cannot_go_below_zero():
    with pytest.raises(RequestValidationError) as raised:
        build_document_ir(sample_request(discount={"amount": "15"}, deposit={"amount": "6"}))
    assert [issue.code for issue in raised.value.issues] == ["deductions_exceed_subtotal"]
    whole = build_document_ir(sample_request(discount={"percent": "100"}))
    assert whole.derived_totals["grand_total"] == "0.00"


def test_thai_invoice_prints_them(tmp_path):
    request = sample_request(line_items=ITEMS, locale="th-TH", title="ใบแจ้งหนี้", discount={"percent": "10"},
                             deposit={"amount": "5000", "reference": "RC-2569-0003"})
    result = jobs.run_invoice_job(request, tmp_path, "inv")
    assert result.status == "accepted", result.qa
    docx = _normalize_text(_docx_text(result.manifest_path.parent / "document.docx"))
    for text in (_normalize_text(pdf_text(result)), docx):
        for expected in ("รวมเงิน: 25,000.00 บาท", "ส่วนลด 10%: 2,500.00 บาท", "หักเงินมัดจำ (RC-2569-0003): 5,000.00 บาท",
                         "ยอดก่อนภาษีมูลค่าเพิ่ม: 17,500.00 บาท", "ภาษีมูลค่าเพิ่ม: 1,225.00 บาท",
                         "ยอดรวมทั้งสิ้น: 18,725.00 บาท", "(หนึ่งหมื่นแปดพันเจ็ดร้อยยี่สิบห้าบาทถ้วน)"):
            assert expected in text, expected


def test_english_quotation_with_a_discount(tmp_path):
    request = sample_request(template_id="quotation", title="Quotation", locale="en-US", line_items=ITEMS, discount={"amount": "1000"})
    result = jobs.run_invoice_job(request, tmp_path, "q")
    assert result.status == "accepted", result.qa
    text = _normalize_text(pdf_text(result))
    for expected in ("Item total: 25,000.00 THB", "Discount: 1,000.00 THB", "Amount before VAT: 24,000.00 THB",
                     "Tax: 1,680.00 THB", "Total: 25,680.00 THB"):
        assert expected in text, expected


def test_qa_catches_wrong_deduction_arithmetic(tmp_path):
    request = sample_request(line_items=ITEMS, discount={"amount": "1000"})
    result = jobs.run_invoice_job(request, tmp_path, "inv")
    ir = build_document_ir(request)
    assert qa_document(ir, [], result.manifest_path.parent).issues == []
    ir.derived_totals["net_before_tax"] = "24500.00"
    found = [issue["code"] for issue in qa_document(ir, [], result.manifest_path.parent).issues]
    assert "net_before_tax_mismatch" in found and "grand_total_mismatch" in found
    del ir.derived_totals["net_before_tax"]
    assert "totals_missing" in [issue["code"] for issue in qa_document(ir, [], result.manifest_path.parent).issues]
