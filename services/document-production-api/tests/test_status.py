"""Document status: drafts take no number and are marked; void cancels an issued number for good."""

import json
from zipfile import ZipFile

from document_ir import DocumentIR, DocumentRequest, validate_request
from document_production import jobs
from document_production.job_store import JobStore
from document_production.recipe import build_document_ir
from pypdf import PdfReader
from test_recipe import sample_request


def numbered(**overrides):
    request = sample_request(**overrides)
    request.pop("document_id")
    request["numbering"] = {"series": "INV"}
    return request


def voiding(document_id: str, reason: str = "ออกซ้ำกับใบเดิม", **overrides):
    return sample_request(document_id=document_id, status="void", void_reason=reason, **overrides)


def ir_of(result) -> dict:
    return json.loads((result.manifest_path.parent / "ir.json").read_text(encoding="utf-8"))


def docx_xml(result, part: str) -> str:
    with ZipFile(result.manifest_path.parent / "document.docx") as archive:
        names = [name for name in archive.namelist() if name.startswith(f"word/{part}")]
        return " ".join(archive.read(name).decode("utf-8") for name in names)


def pdf_text(result) -> str:
    return " ".join(page.extract_text() or "" for page in PdfReader(str(result.manifest_path.parent / "document.pdf")).pages)


def codes(request) -> list[str]:
    return [issue.code for issue in validate_request(request)]


def test_status_rules():
    assert codes(sample_request(status="draft")) == []
    draft_without_number = sample_request(status="draft")
    draft_without_number.pop("document_id")
    assert codes(draft_without_number) == []
    assert codes(numbered(status="draft")) == []
    assert codes(voiding("INV-2569-0001")) == []
    no_id = voiding("x")
    no_id.pop("document_id")
    assert codes(no_id) == ["void_needs_document_id"]
    assert codes(sample_request(status="void")) == ["void_reason_required"]
    assert codes(sample_request(void_reason="typo")) == ["void_reason_without_void"]
    assert codes(numbered(status="void", void_reason="typo")) == ["void_needs_document_id"]


def test_issued_requests_and_documents_dump_as_before():
    request = DocumentRequest.model_validate(sample_request())
    assert "status" not in request.model_dump(mode="json")
    assert "void_reason" not in request.model_dump(mode="json")
    ir = build_document_ir(sample_request()).model_dump(mode="json")
    assert "status" not in ir and "void_reason" not in ir
    voided = DocumentRequest.model_validate(voiding("doc-001")).model_dump(mode="json")
    assert voided["status"] == "void" and voided["void_reason"] == "ออกซ้ำกับใบเดิม"
    assert DocumentIR.model_validate(build_document_ir(voiding("doc-001")).model_dump(mode="json")).status == "void"


def test_a_draft_takes_no_number_and_is_marked_on_every_page(tmp_path):
    draft = jobs.run_invoice_job(numbered(status="draft"), tmp_path, "draft-1")
    assert draft.status == "accepted"
    ir = ir_of(draft)
    assert ir["document_id"] == "ร่าง"
    assert ir["status"] == "draft"
    assert "numbering" not in draft.metadata
    assert draft.metadata["document_status"] == {"status": "draft"}
    text = pdf_text(draft)
    assert "สถานะ: ร่าง ยังไม่ใช่ฉบับจริง" in text
    assert "ร่าง · หน้า 1" in text
    assert "ร่าง" in docx_xml(draft, "header")
    # The draft took no number: the first issued invoice is still 0001.
    issued = jobs.run_invoice_job(numbered(), tmp_path, "issued-1")
    assert ir_of(issued)["document_id"] == "INV-2569-0001"
    assert "status" not in ir_of(issued)
    assert "document_status" not in issued.metadata


def test_an_english_draft_with_its_own_number(tmp_path):
    draft = jobs.run_invoice_job(sample_request(status="draft", locale="en-US", document_id="Q-7"), tmp_path, "draft-en")
    assert draft.status == "accepted"
    assert ir_of(draft)["document_id"] == "Q-7"
    assert "Status: Draft, not yet issued" in pdf_text(draft)
    assert "DRAFT" in docx_xml(draft, "header")


def test_void_cancels_an_issued_number_for_good(tmp_path):
    issued = jobs.run_invoice_job(numbered(), tmp_path, "issue")
    number = ir_of(issued)["document_id"]
    void = jobs.run_invoice_job(voiding(number), tmp_path, "void")
    assert void.status == "accepted", void.qa
    assert ir_of(void)["status"] == "void"
    assert void.metadata["document_status"] == {"status": "void", "void_reason": "ออกซ้ำกับใบเดิม"}
    text = pdf_text(void)
    assert "สถานะ: ยกเลิกแล้ว" in text and "เหตุผลที่ยกเลิก: ออกซ้ำกับใบเดิม" in text
    assert "ยกเลิก" in docx_xml(void, "header")
    assert JobStore(tmp_path).document_status(number) == {"status": "void", "void_reason": "ออกซ้ำกับใบเดิม"}

    reissued = jobs.run_invoice_job(sample_request(document_id=number), tmp_path, "reissue")
    assert reissued.status == "failed"
    assert [issue["code"] for issue in reissued.qa["issues"]] == ["document_voided"]
    again = jobs.run_invoice_job(voiding(number, "ซ้ำ"), tmp_path, "void-again")
    assert [issue["code"] for issue in again.qa["issues"]] == ["document_already_void"]
    replay = jobs.run_invoice_job(voiding(number), tmp_path, "void")
    assert replay.status == "accepted" and replay.job_id == void.job_id
    # The voided number is not handed out again.
    assert ir_of(jobs.run_invoice_job(numbered(), tmp_path, "next"))["document_id"] == "INV-2569-0002"


def test_only_a_document_issued_here_can_be_voided(tmp_path):
    unknown = jobs.run_invoice_job(voiding("INV-2569-0099"), tmp_path, "void-unknown")
    assert unknown.status == "failed"
    assert [issue["code"] for issue in unknown.qa["issues"]] == ["document_not_issued"]
    draft = jobs.run_invoice_job(sample_request(status="draft", document_id="doc-9"), tmp_path, "draft")
    assert draft.status == "accepted"
    assert JobStore(tmp_path).document_status("doc-9") is None
    assert [issue["code"] for issue in jobs.run_invoice_job(voiding("doc-9"), tmp_path, "void-draft").qa["issues"]] == ["document_not_issued"]


def test_a_failed_void_leaves_the_document_issued(tmp_path, monkeypatch):
    jobs.run_invoice_job(sample_request(document_id="doc-5"), tmp_path, "issue")

    def broken(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(jobs, "render_document", broken)
    assert jobs.run_invoice_job(voiding("doc-5"), tmp_path, "void").status == "failed"
    assert JobStore(tmp_path).document_status("doc-5") == {"status": "issued", "void_reason": None}


def test_an_issued_job_never_turns_a_void_number_back(tmp_path):
    store = JobStore(tmp_path)
    store.record_status(document_id="A", status="issued", key_hash="k1")
    store.record_status(document_id="A", status="void", key_hash="k2", void_reason="typo")
    store.record_status(document_id="A", status="issued", key_hash="k3")
    assert store.document_status("A") == {"status": "void", "void_reason": "typo"}
