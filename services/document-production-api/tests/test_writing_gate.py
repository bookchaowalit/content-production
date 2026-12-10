"""Plain-writing gate: high findings stop a job before rendering; the rest are recorded."""

import hashlib
import json
from pathlib import Path

import pytest
from document_production import writing
from document_production.cli import main
from document_production.jobs import (
    run_document_job,
    run_proposal_job,
    run_transcript_job,
)
from document_production.proposal import build_proposal_ir

PROPOSAL = {
    "schema_version": "proposal-request.v1",
    "document_id": "wg-2026-001",
    "title": "ข้อเสนองานผลิตสื่อ",
    "locale": "th-TH",
    "currency": "THB",
    "customer_name": "ร้านตัวอย่าง",
    "issue_date": "2026-09-30",
    "objective": ["เพิ่มยอดขายช่วงเปิดตัวเสื้อลายใหม่"],
    "scope": ["ออกแบบภาพโปรโมต 30 ชิ้น", "ภาพสินค้า 3D 3 มุม"],
    "line_items": [{"description": "ภาพโปรโมต 30 ชิ้น", "quantity": "1", "unit_price": "4500.00", "tax_rate": "7"}],
    "terms": ["ชำระ 50% ก่อนเริ่มงาน"],
}
CANARY = "CANARY-7f3a"
PLACEHOLDER_SCOPE = {**PROPOSAL, "scope": ["ออกแบบภาพโปรโมต 30 ชิ้น", f"ส่งงานให้ [ระบุชื่อผู้ติดต่อ {CANARY}]"]}
INVOICE = {
    "template_id": "invoice",
    "template_version": "1",
    "document_id": "wg-inv-001",
    "currency": "THB",
    "title": "ใบแจ้งหนี้",
    "customer_name": "ร้านตัวอย่าง",
    "issue_date": "2026-09-30",
    "line_items": [{"description": "งานออกแบบ", "quantity": "1", "unit_price": "1000.00", "tax_rate": "7"}],
}
TRANSCRIPT = {
    "schema_version": "transcript-document-request.v1",
    "document_id": "wg-tr-001",
    "title": "บทถอดเสียง",
    "locale": "th-TH",
    "issue_date": "2026-09-26",
    "source_name": "demo.mp4",
    "language": "th",
    "source_tool": "faster-whisper",
    "segments": [{"start_seconds": 0.0, "end_seconds": 2.5, "text": "TODO แล้วก็ หวังว่าข้อมูลนี้จะเป็นประโยชน์"}],
}


def test_vendored_checker_matches_the_pinned_source() -> None:
    # Update CHECKER_SOURCE (commit and sha256) together with the vendored file.
    assert writing.checker_sha256() == writing.CHECKER_SOURCE["sha256"]


def test_clean_proposal_passes_and_records_the_check(tmp_path: Path) -> None:
    result = run_proposal_job(PROPOSAL, tmp_path, "clean")
    assert result.status == "accepted", result.qa
    check = result.qa["writing"]
    assert check["status"] == "passed"
    assert check["doc_type"] == "proposal"
    assert check["checker"] == writing.CHECKER_ID
    assert check["counts"]["high"] == 0
    manifest = json.loads(Path(result.manifest_path).read_text(encoding="utf-8"))
    assert manifest["qa"]["writing"] == check


def test_layout_rules_are_left_to_the_recipe() -> None:
    # proposal@1 has no summary or next-step heading; the checker alone would call it incomplete.
    result = writing.check_document(build_proposal_ir(PROPOSAL))
    assert not {item["rule"] for item in result.findings} & writing.LAYOUT_RULES
    assert result.status == "passed"


def test_placeholder_blocks_the_job_before_rendering(tmp_path: Path) -> None:
    result = run_proposal_job(PLACEHOLDER_SCOPE, tmp_path, "placeholder")
    assert result.status == "failed"
    assert result.error_code == "writing_check_failed"
    assert result.artifacts == []
    assert result.manifest_path is None
    assert [issue["code"] for issue in result.qa["issues"]] == ["writing_placeholder"]
    assert result.qa["issues"][0]["message"].startswith("sections[1].paragraphs[1]: ")
    assert result.qa["writing"]["status"] == "blocked"
    job_dir = tmp_path / "jobs" / result.job_id
    assert not (job_dir / "document.docx").exists()
    assert not (job_dir / "document.pdf").exists()
    trace = json.loads((job_dir / "trace.json").read_text(encoding="utf-8"))
    assert [step["stage"] for step in trace["steps"]][:3] == ["validate", "recipe", "writing"]
    assert trace["steps"][2]["status"] == "failed"


def test_blocked_result_never_echoes_document_text(tmp_path: Path) -> None:
    result = run_proposal_job(PLACEHOLDER_SCOPE, tmp_path, "canary")
    assert CANARY not in json.dumps(result.to_dict(), ensure_ascii=False)
    trace = (tmp_path / "jobs" / result.job_id / "trace.json").read_text(encoding="utf-8")
    assert CANARY not in trace


def test_chatbot_residue_blocks_an_invoice(tmp_path: Path) -> None:
    request = {**INVOICE, "notes": "หวังว่าข้อมูลนี้จะเป็นประโยชน์ หากมีคำถามเพิ่มเติม ติดต่อได้เลย"}
    result = run_document_job(request, tmp_path, "residue")
    assert result.error_code == "writing_check_failed"
    assert {issue["code"] for issue in result.qa["issues"]} == {"writing_residue"}


def test_clean_invoice_still_renders(tmp_path: Path) -> None:
    result = run_document_job(INVOICE, tmp_path, "invoice")
    assert result.status == "accepted", result.qa
    assert result.qa["writing"]["status"] == "passed"


def test_warn_gate_renders_and_records_the_findings(tmp_path: Path) -> None:
    result = run_proposal_job(PLACEHOLDER_SCOPE, tmp_path, "warn", writing_gate="warn")
    assert result.status == "accepted", result.qa
    check = result.qa["writing"]
    assert check["status"] == "overridden"
    assert check["gate"] == "warn"
    assert check["counts"]["high"] == 1
    assert check["verdict"] == "revise"


def test_warn_gate_is_part_of_the_request_hash(tmp_path: Path) -> None:
    accepted = run_proposal_job(PROPOSAL, tmp_path, "same-key", writing_gate="warn")
    assert accepted.status == "accepted"
    from document_production.jobs import IdempotencyConflict

    with pytest.raises(IdempotencyConflict):
        run_proposal_job(PROPOSAL, tmp_path, "same-key")


def test_transcripts_are_verbatim_and_not_checked(tmp_path: Path) -> None:
    result = run_transcript_job(TRANSCRIPT, tmp_path, "transcript")
    assert result.status == "accepted", result.qa
    assert result.qa["writing"]["status"] == "skipped"


def test_cli_blocks_then_warn_flag_renders(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    source = tmp_path / "proposal.json"
    source.write_text(json.dumps(PLACEHOLDER_SCOPE, ensure_ascii=False), encoding="utf-8")
    args = ["proposal", "--input", str(source), "--output", str(tmp_path / "out")]
    assert main([*args, "--idempotency-key", "cli-1"]) == 2
    assert "writing check failed" in capsys.readouterr().err
    assert main([*args, "--idempotency-key", "cli-2", "--writing-gate", "warn"]) == 0


def test_text_map_points_at_request_fields() -> None:
    text, locations = writing.document_text(build_proposal_ir(PROPOSAL))
    lines = text.splitlines()
    assert lines[0] == "# ข้อเสนองานผลิตสื่อ"
    by_location = {location: lines[number - 1] for number, location in locations.items()}
    assert by_location["sections[1].paragraphs[0]"] == "1. ออกแบบภาพโปรโมต 30 ชิ้น"
    assert by_location["sections[2].tables[0].rows[0]"].startswith("| ภาพโปรโมต 30 ชิ้น |")
    assert hashlib.sha256(text.encode()).hexdigest() == hashlib.sha256(writing.document_text(build_proposal_ir(PROPOSAL))[0].encode()).hexdigest()


def test_api_reports_blocked_text_as_a_client_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from document_production.main import app
    from fastapi.testclient import TestClient

    monkeypatch.setenv("DOCUMENT_PRODUCTION_OUTPUT_ROOT", str(tmp_path))
    payload = {"idempotency_key": "api-writing", **INVOICE, "notes": f"รายละเอียด TODO {CANARY}"}
    response = TestClient(app).post("/v1/documents/jobs", json=payload)
    assert response.status_code == 422
    detail = response.json()["detail"]
    assert detail["code"] == "writing_check_failed"
    assert detail["qa"]["issues"][0]["code"] == "writing_placeholder"
    assert CANARY not in response.text


def test_thai_closing_line_blocks_a_proposal(tmp_path: Path) -> None:
    request = {**PROPOSAL, "terms": ["ชำระ 50% ก่อนเริ่มงาน", "หวังว่าข้อเสนอนี้จะเป็นประโยชน์"]}
    result = run_proposal_job(request, tmp_path, "closing")
    assert result.error_code == "writing_check_failed"
    assert [issue["code"] for issue in result.qa["issues"]] == ["writing_residue"]
    assert result.qa["issues"][0]["message"].startswith("sections[3].paragraphs[1]: ")


def test_ordinary_hope_in_a_proposal_passes(tmp_path: Path) -> None:
    request = {**PROPOSAL, "terms": ["ชำระ 50% ก่อนเริ่มงาน", "หวังว่าข้อเสนอนี้จะได้รับการพิจารณาภายในเดือนนี้"]}
    result = run_proposal_job(request, tmp_path, "ordinary")
    assert result.status == "accepted", result.qa


def test_thai_bracket_gap_blocks_a_proposal(tmp_path: Path) -> None:
    request = {**PROPOSAL, "scope": ["ถ่ายทำที่ร้าน [วันที่ถ่าย]", "ออกแบบภาพโปรโมต 30 ชิ้น"]}
    result = run_proposal_job(request, tmp_path, "thai-gap")
    assert result.error_code == "writing_check_failed"
    assert [finding["rule"] for finding in result.qa["writing"]["findings"] if finding["severity"] == "high"] == ["placeholder"]
    assert result.qa["writing"]["findings"][0]["location"] == "sections[1].paragraphs[0]"


def test_numbered_reference_in_a_proposal_passes(tmp_path: Path) -> None:
    request = {**PROPOSAL, "terms": ["ชำระ 50% ก่อนเริ่มงาน", "ราคาตามตารางค่าบริการ [1] ที่ส่งให้เมื่อเดือนก่อน"]}
    result = run_proposal_job(request, tmp_path, "reference")
    assert result.status == "accepted", result.qa
