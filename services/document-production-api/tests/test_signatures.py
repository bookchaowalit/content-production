"""Signature block: Word Signature Lines in the DOCX, signature fields in the PDF, checked by QA."""

import re
from zipfile import ZipFile

import pytest
from document_ir import DocumentIR, DocumentRequest
from document_production import jobs
from document_production.manual import build_word_guide
from document_production.qa import (
    _docx_text,
    _normalize_text,
    docx_signature_lines,
    qa_document,
)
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


def docx_xml(result) -> str:
    with ZipFile(result.manifest_path.parent / "document.docx") as archive:
        return archive.read("word/document.xml").decode()


def test_requests_without_signatures_dump_and_render_as_before(tmp_path):
    request = DocumentRequest.model_validate(sample_request())
    assert "signatures" not in request.model_dump(mode="json")
    ir = build_document_ir(sample_request())
    assert "signatures" not in ir.model_dump(mode="json")
    result = jobs.run_invoice_job(sample_request(), tmp_path, "plain")
    assert result.status == "accepted", result.qa
    assert sig_fields(result) == {}
    assert docx_signature_lines(result.manifest_path.parent / "document.docx") == []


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
    assert len(steps) == 6
    assert steps[1].tool == "Insert ▸ Text ▸ Signature Line"
    assert steps[1].value == "Suggested signer = นายสมชาย ใจดี / Suggested signer's title = ผู้รับเงิน"
    assert "(เว้นว่าง)" in steps[3].value
    assert steps[2].value == "วันที่ ......../......../........"


def test_docx_has_word_signature_lines(tmp_path):
    request = sample_request(locale="th-TH", title="ใบแจ้งหนี้", signatures=SIGNERS)
    first = jobs.run_invoice_job(request, tmp_path / "a", "a")
    docx = first.manifest_path.parent / "document.docx"
    assert docx_signature_lines(docx) == [("นายสมชาย ใจดี", "ผู้รับเงิน"), ("", "ผู้มีอำนาจลงนาม")]
    xml = docx_xml(first)
    assert xml.count('issignatureline="t"') == 2
    assert xml.count('id="_x0000_t75"') == 1  # the picture shape type is defined once
    assert 'o:signinginstructions="ตรวจเอกสารให้ถูกต้องก่อนลงนาม"' in xml
    # Each line shows a PNG picture that Word swaps for the signature once signed.
    with ZipFile(docx) as archive:
        rels = archive.read("word/_rels/document.xml.rels").decode()
        for rid in re.findall(r'<v:imagedata r:id="(rId\d+)"', xml):
            target = re.search(rf'Id="{rid}"[^>]*Target="([^"]+)"', rels) or re.search(rf'Target="([^"]+)"[^>]*Id="{rid}"', rels)
            assert archive.read("word/" + target.group(1))[:8] == b"\x89PNG\r\n\x1a\n"
    # Same request, same line ids: the DOCX stays reproducible.
    second = jobs.run_invoice_job(request, tmp_path / "b", "b")
    ids = re.compile(r'o:signatureline[^>]* id="(\{[0-9A-F-]+\})"')
    assert ids.findall(xml) == ids.findall(docx_xml(second)) and len(set(ids.findall(xml))) == 2


def test_signature_line_picture_fits_long_names():
    import io

    from document_production.renderers import signature_line_png
    from PIL import Image

    picture = Image.open(io.BytesIO(signature_line_png("(" + "ก" * 100 + ")", "ผู้มีอำนาจลงนาม", 150)))
    assert picture.size == (600, 384)
