"""Issuer letterhead on invoice@1 and quotation@1: name, address, tax ID, contacts and an optional verified logo."""

import hashlib
import json
from pathlib import Path

import pytest
from document_ir import DocumentRequest, thai_tax_id_valid
from document_production.jobs import run_invoice_job
from document_production.manual import build_word_guide
from document_production.qa import qa_document
from document_production.recipe import RequestValidationError, build_document_ir
from document_production.renderers import (
    LOGO_HEIGHT_MM,
    LOGO_MAX_WIDTH_MM,
    logo_size_mm,
    render_document,
)
from docx import Document
from PIL import Image
from test_recipe import sample_request

EXAMPLE = Path(__file__).parents[1] / "examples" / "invoice-issuer-th.json"
ISSUER = {
    "name": "บริษัท ผู้ขายตัวอย่าง จำกัด",
    "address": ["99/9 ถนนตัวอย่าง แขวงตัวอย่าง", "เขตตัวอย่าง กรุงเทพมหานคร 10100"],
    "tax_id": "0123456789016",
    "branch": "สำนักงานใหญ่",
    "contact": ["โทร 02-000-0000", "billing@example.co.th"],
}


def _logo(folder: Path, size: tuple[int, int] = (300, 120), name: str = "logo.png") -> dict[str, object]:
    path = folder / name
    Image.new("RGB", size, (31, 78, 121)).save(path)
    data = path.read_bytes()
    return {"name": name, "media_type": "image/png", "content_hash": hashlib.sha256(data).hexdigest(), "byte_size": len(data)}


def test_thai_tax_id_check_digit():
    assert thai_tax_id_valid("0123456789016")
    assert not thai_tax_id_valid("0123456789017")
    assert not thai_tax_id_valid("012345678901")


def test_a_mistyped_thai_tax_id_is_rejected_and_other_formats_pass():
    with pytest.raises(RequestValidationError) as error:
        build_document_ir(sample_request(issuer={**ISSUER, "tax_id": "0-1234-56789-01-7"}))
    assert [issue.code for issue in error.value.issues] == ["issuer_tax_id_invalid"]
    ir = build_document_ir(sample_request(locale="en-US", issuer={**ISSUER, "tax_id": "DE123456789"}))
    assert "Tax ID: DE123456789 (สำนักงานใหญ่)" in ir.issuer.lines


def test_requests_and_irs_without_an_issuer_dump_as_before():
    request = DocumentRequest.model_validate(sample_request())
    assert "issuer" not in request.model_dump(mode="json")
    assert "issuer" not in build_document_ir(request).model_dump(mode="json")


def test_letterhead_lines_are_labelled_for_the_locale():
    ir = build_document_ir(json.loads(EXAMPLE.read_text(encoding="utf-8")))
    assert ir.issuer.name == ISSUER["name"]
    assert ir.issuer.lines == [
        *ISSUER["address"],
        "เลขประจำตัวผู้เสียภาษี: 0123456789016 (สำนักงานใหญ่)",
        "โทร 02-000-0000 · billing@example.co.th",
    ]
    branch_only = build_document_ir(sample_request(locale="en-US", issuer={"name": "Seller Co.", "branch": "Head office"}))
    assert branch_only.issuer.lines == ["Branch: Head office"]


def test_logo_without_an_image_folder_is_left_out_and_recorded(tmp_path):
    ir = build_document_ir(sample_request(issuer={**ISSUER, "logo": _logo(tmp_path)}))
    assert ir.issuer.logo is None
    assert ir.assumptions["issuer_logo"] == "not embedded: no image folder was given"


def test_logo_must_match_its_hash_and_size(tmp_path):
    logo = _logo(tmp_path)
    with pytest.raises(RequestValidationError) as missing:
        build_document_ir(sample_request(issuer={**ISSUER, "logo": {**logo, "name": "other.png"}}), image_root=tmp_path)
    assert [issue.code for issue in missing.value.issues] == ["issuer_logo_file_missing"]
    with pytest.raises(RequestValidationError) as mismatch:
        build_document_ir(sample_request(issuer={**ISSUER, "logo": {**logo, "byte_size": logo["byte_size"] + 1}}), image_root=tmp_path)
    assert [issue.code for issue in mismatch.value.issues] == ["issuer_logo_file_mismatch"]


def test_logo_box_keeps_the_aspect_ratio(tmp_path):
    _logo(tmp_path, (300, 120), "wide.png")
    _logo(tmp_path, (900, 100), "banner.png")
    assert logo_size_mm(str(tmp_path / "wide.png")) == pytest.approx((LOGO_HEIGHT_MM * 2.5, LOGO_HEIGHT_MM))
    assert logo_size_mm(str(tmp_path / "banner.png")) == pytest.approx((LOGO_MAX_WIDTH_MM, LOGO_MAX_WIDTH_MM / 9))


def test_letterhead_renders_above_the_title_and_passes_qa(tmp_path):
    images = tmp_path / "images"
    images.mkdir()
    request = json.loads(EXAMPLE.read_text(encoding="utf-8"))
    request["issuer"]["logo"] = _logo(images)
    ir = build_document_ir(request, image_root=images)
    out = tmp_path / "out"
    artifacts = render_document(ir, out)
    assert qa_document(ir, artifacts, out).status == "passed"

    document = Document(str(out / "document.docx"))
    assert len(document.inline_shapes) == 1
    texts = [paragraph.text for paragraph in document.paragraphs if paragraph.text]
    assert texts[: 2 + len(ir.issuer.lines)] == [ir.issuer.name, *ir.issuer.lines, ir.title]
    name = next(paragraph for paragraph in document.paragraphs if paragraph.text == ir.issuer.name)
    assert all(run.bold for run in name.runs)


def test_invoice_job_embeds_the_logo_only_with_an_image_folder(tmp_path):
    images = tmp_path / "images"
    images.mkdir()
    request = sample_request(locale="th-TH", issuer={**ISSUER, "logo": _logo(images)})
    with_logo = run_invoice_job(request, tmp_path / "a", "issuer-001", image_root=images)
    without = run_invoice_job(request, tmp_path / "b", "issuer-001")
    assert with_logo.status == without.status == "accepted"
    assert with_logo.qa["status"] == without.qa["status"] == "passed"
    assert len(Document(str(with_logo.manifest_path.parent / "document.docx")).inline_shapes) == 1
    assert len(Document(str(without.manifest_path.parent / "document.docx")).inline_shapes) == 0


def test_word_guide_builds_the_letterhead_before_the_title(tmp_path):
    images = tmp_path / "images"
    images.mkdir()
    ir = build_document_ir(sample_request(locale="th-TH", issuer={**ISSUER, "logo": _logo(images)}), image_root=images)
    steps = [step for step in build_word_guide(ir).steps if step.section in {"หัวจดหมาย", "หัวเอกสาร"}]
    assert [step.value for step in steps[: 2 + len(ir.issuer.lines)]] == ["logo.png", ir.issuer.name, *ir.issuer.lines]
    assert steps[2 + len(ir.issuer.lines)].value == ir.title
    assert steps[2 + len(ir.issuer.lines)].target == "บรรทัดถัดจากหัวจดหมาย"
