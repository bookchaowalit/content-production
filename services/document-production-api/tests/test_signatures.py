"""Signature block: lines to sign in the DOCX, signature fields in the PDF, checked by QA."""

import pytest
from document_ir import DocumentIR, DocumentRequest
from document_production import jobs
from document_production.manual import build_word_guide
from document_production.qa import _docx_text, _normalize_text, qa_document
from document_production.recipe import build_document_ir
from document_production.renderers import render_document
from pydantic import ValidationError
from pypdf import PdfReader
from test_recipe import sample_request
from test_status import pdf_text

SIGNERS = [{"label": "ผู้รับเงิน", "name": "นายสมชาย ใจดี"}, {"label": "ผู้มีอำนาจลงนาม"}]


def sig_fields(result) -> dict:
    fields = PdfReader(str(result.manifest_path.parent / "document.pdf")).get_fields() or {}
    return {name: field.get("/FT") for name, field in fields.items()}


def test_requests_without_signatures_dump_and_render_as_before(tmp_path):
    request = DocumentRequest.model_validate(sample_request())
    assert "signatures" not in request.model_dump(mode="json")
    ir = build_document_ir(sample_request())
    assert "signatures" not in ir.model_dump(mode="json")
    result = jobs.run_invoice_job(sample_request(), tmp_path, "plain")
    assert result.status == "accepted", result.qa
    assert sig_fields(result) == {}


def test_signature_limits():
    with pytest.raises(ValidationError):
        DocumentRequest.model_validate(sample_request(signatures=[{"label": "a"}] * 4))
    with pytest.raises(ValidationError):
        DocumentRequest.model_validate(sample_request(signatures=[{"label": ""}]))
    with pytest.raises(ValidationError):
        DocumentRequest.model_validate(sample_request(signatures=[{"label": "x" * 61}]))
    ir = build_document_ir(sample_request(signatures=SIGNERS))
    assert [(s.label, s.name) for s in ir.signatures] == [("ผู้รับเงิน", "นายสมชาย ใจดี"), ("ผู้มีอำนาจลงนาม", None)]
    assert DocumentIR.model_validate(ir.model_dump(mode="json")).signatures == ir.signatures


def test_thai_invoice_gets_lines_and_signature_fields(tmp_path):
    request = sample_request(locale="th-TH", title="ใบแจ้งหนี้", signatures=SIGNERS)
    result = jobs.run_invoice_job(request, tmp_path, "inv")
    assert result.status == "accepted", result.qa
    assert sig_fields(result) == {"signature_1": "/Sig", "signature_2": "/Sig"}
    docx = _normalize_text(_docx_text(result.manifest_path.parent / "document.docx"))
    for text in (_normalize_text(pdf_text(result)), docx):
        for expected in ("(นายสมชาย ใจดี)", "ผู้รับเงิน", "ผู้มีอำนาจลงนาม", "วันที่ ......../......../........"):
            assert expected in text, expected
    assert len(PdfReader(str(result.manifest_path.parent / "document.pdf")).pages) == 1


def test_english_quotation_with_three_signers(tmp_path):
    signers = [{"label": "Prepared by"}, {"label": "Approved by"}, {"label": "Customer"}]
    request = sample_request(template_id="quotation", title="Quotation", locale="en-US", signatures=signers)
    result = jobs.run_invoice_job(request, tmp_path, "q")
    assert result.status == "accepted", result.qa
    assert sorted(sig_fields(result)) == ["signature_1", "signature_2", "signature_3"]
    text = _normalize_text(pdf_text(result))
    for expected in ("Prepared by", "Approved by", "Customer", "Date ......../......../........"):
        assert expected in text, expected


def test_qa_catches_a_missing_signature_field(tmp_path):
    ir = build_document_ir(sample_request(signatures=SIGNERS))
    artifacts = render_document(ir, tmp_path)
    assert qa_document(ir, artifacts, tmp_path).issues == []
    ir.signatures.append(ir.signatures[0].model_copy(update={"label": "พยาน"}))
    found = [issue["code"] for issue in qa_document(ir, artifacts, tmp_path).issues]
    assert "signature_field_missing" in found and "document_text_missing" in found


def test_word_guide_shows_the_signature_block():
    ir = build_document_ir(sample_request(locale="th-TH", signatures=SIGNERS))
    steps = [step for step in build_word_guide(ir).steps if step.section == "ช่องลงนาม"]
    assert len(steps) == 4
    assert "(นายสมชาย ใจดี) / ผู้รับเงิน" in steps[1].value
    assert steps[-1].tool == "Insert ▸ Text ▸ Signature Line"
