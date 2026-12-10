"""Buyer address, tax ID and branch under the customer line of invoice@1 and quotation@1."""

import json
from pathlib import Path

import pytest
from document_ir import DocumentRequest
from document_production.manual import build_word_guide
from document_production.qa import _critical_texts, qa_document
from document_production.recipe import RequestValidationError, build_document_ir
from document_production.renderers import _header_lines, render_document
from docx import Document
from test_recipe import sample_request

EXAMPLE = Path(__file__).parents[1] / "examples" / "invoice-issuer-th.json"
BUYER = {
    "customer_address": ["1 อาคารลูกค้าตัวอย่าง ถนนตัวอย่าง", "เขตตัวอย่าง กรุงเทพมหานคร 10500"],
    "customer_tax_id": "0987654321092",
    "customer_branch": "สาขาที่ 00001",
}


def test_requests_and_irs_without_buyer_details_dump_as_before():
    request = DocumentRequest.model_validate(sample_request())
    dumped = request.model_dump(mode="json")
    assert not {"customer_address", "customer_tax_id", "customer_branch"} & set(dumped)
    assert "customer_lines" not in build_document_ir(request).model_dump(mode="json")


def test_buyer_lines_are_labelled_for_the_locale():
    thai = build_document_ir(sample_request(**BUYER))
    assert thai.customer_lines == [*BUYER["customer_address"], "เลขประจำตัวผู้เสียภาษี: 0987654321092 (สาขาที่ 00001)"]
    english = build_document_ir(sample_request(locale="en-US", customer_tax_id="DE123456789", customer_branch="Head office"))
    assert english.customer_lines == ["Tax ID: DE123456789 (Head office)"]
    branch_only = build_document_ir(sample_request(customer_branch="สำนักงานใหญ่"))
    assert branch_only.customer_lines == ["สาขา: สำนักงานใหญ่"]


def test_a_mistyped_buyer_tax_id_is_rejected():
    with pytest.raises(RequestValidationError) as error:
        build_document_ir(sample_request(customer_tax_id="0987654321093"))
    assert [issue.code for issue in error.value.issues] == ["customer_tax_id_invalid"]


def test_qa_requires_every_buyer_line():
    ir = build_document_ir(sample_request(**BUYER))
    assert set(ir.customer_lines) <= set(_critical_texts(ir))


def test_buyer_details_render_under_the_customer_line(tmp_path):
    ir = build_document_ir(json.loads(EXAMPLE.read_text(encoding="utf-8")))
    artifacts = render_document(ir, tmp_path)
    assert qa_document(ir, artifacts, tmp_path).status == "passed"
    texts = [paragraph.text for paragraph in Document(str(tmp_path / "document.docx")).paragraphs if paragraph.text]
    customer, number, issued = _header_lines(ir)
    start = texts.index(customer)
    assert texts[start : start + len(ir.customer_lines) + 3] == [customer, *ir.customer_lines, number, issued]


def test_word_guide_types_the_buyer_lines_after_the_customer_line():
    ir = build_document_ir(sample_request(**BUYER))
    values = [step.value for step in build_word_guide(ir).steps if step.section == "หัวเอกสาร"]
    customer, number, issued = _header_lines(ir)
    assert values[1:] == [customer, *ir.customer_lines, number, issued]
