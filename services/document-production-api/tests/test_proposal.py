"""proposal@1: numbered scope/deliverables/timeline, one priced table, validity term."""

import json
from pathlib import Path

import pytest
from document_production.cli import main
from document_production.jobs import run_proposal_job
from document_production.proposal import (
    build_proposal_ir,
    load_proposal_request_schema,
    proposal_request_schema,
)
from docx import Document
from pydantic import ValidationError

PROPOSAL = {
    "schema_version": "proposal-request.v1",
    "document_id": "pp-2026-001",
    "title": "ข้อเสนองานผลิตสื่อ",
    "locale": "th-TH",
    "currency": "THB",
    "customer_name": "ร้านตัวอย่าง",
    "issue_date": "2026-09-30",
    "valid_until": "2026-10-30",
    "objective": ["เพิ่มยอดขายช่วงเปิดตัวเสื้อลายใหม่"],
    "scope": ["ออกแบบภาพโปรโมต 30 ชิ้น", "ภาพสินค้า 3D 3 มุม"],
    "deliverables": [{"name": "ภาพโปรโมต", "description": "PNG + PDF สำหรับพิมพ์"}, {"name": "ไฟล์ต้นฉบับ"}],
    "timeline": [{"phase": "ออกแบบ", "duration": "5 วันทำการ"}, {"phase": "แก้ไข", "duration": "2 รอบ"}],
    "line_items": [
        {"description": "ภาพโปรโมต 30 ชิ้น", "quantity": "1", "unit_price": "4500.00", "tax_rate": "7"},
        {"description": "ภาพ 3D", "quantity": "3", "unit_price": "800.00", "tax_rate": "7"},
    ],
    "terms": ["ชำระ 50% ก่อนเริ่มงาน"],
}


def test_proposal_ir_sections_and_totals() -> None:
    ir = build_proposal_ir(PROPOSAL)
    assert [section.heading for section in ir.sections] == [
        "วัตถุประสงค์", "ขอบเขตงาน", "สิ่งที่ส่งมอบ", "ระยะเวลาดำเนินงาน", "ค่าใช้จ่าย", "เงื่อนไข",
    ]
    assert ir.sections[2].paragraphs == ["1. ภาพโปรโมต: PNG + PDF สำหรับพิมพ์", "2. ไฟล์ต้นฉบับ"]
    assert ir.sections[-1].paragraphs[-1] == "2. ข้อเสนอนี้มีผลถึงวันที่ 30 ตุลาคม 2569"
    assert sum(len(section.tables) for section in ir.sections) == 1
    assert ir.derived_totals == {"subtotal": "6900.00", "tax_total": "483.00", "grand_total": "7383.00"}


def test_validity_before_issue_date_is_rejected() -> None:
    with pytest.raises(ValidationError):
        build_proposal_ir({**PROPOSAL, "valid_until": "2026-09-01"})


def test_job_passes_totals_qa(tmp_path: Path) -> None:
    result = run_proposal_job(PROPOSAL, tmp_path, "pp")
    assert result.status == "accepted", result.qa
    text = " ".join(p.text for p in Document(str(Path(result.manifest_path).parent / "document.docx")).paragraphs)
    assert "ขอบเขตงาน" in text and "ยอดรวมทั้งสิ้น: 7,383.00 บาท" in text


def test_sender_section_closes_the_proposal() -> None:
    ir = build_proposal_ir({**PROPOSAL, "prepared_by": "สตูดิโอตัวอย่าง", "contact": ["โทร 081-234-5678", "hello@example.com"]})
    assert ir.sections[-1].heading == "ผู้เสนอ"
    assert ir.sections[-1].paragraphs == ["สตูดิโอตัวอย่าง", "โทร 081-234-5678", "hello@example.com"]
    assert build_proposal_ir(PROPOSAL).sections[-1].heading == "เงื่อนไข"


def test_totals_follow_the_price_table_and_amounts_are_readable(tmp_path: Path) -> None:
    result = run_proposal_job({**PROPOSAL, "prepared_by": "สตูดิโอตัวอย่าง"}, tmp_path, "pp-layout")
    assert result.status == "accepted", result.qa
    document = Document(str(Path(result.manifest_path).parent / "document.docx"))
    paragraphs = [p.text for p in document.paragraphs]
    assert paragraphs.index("ค่าใช้จ่าย") < paragraphs.index("สรุปยอดเงิน") < paragraphs.index("เงื่อนไข")
    assert paragraphs.index("เงื่อนไข") < paragraphs.index("ผู้เสนอ")
    assert "วันที่ออกเอกสาร: 30 กันยายน 2569" in paragraphs
    assert "ยอดรวมก่อนภาษี: 6,900.00 บาท" in paragraphs
    assert "จำนวนเงินตัวอักษร: (เจ็ดพันสามร้อยแปดสิบสามบาทถ้วน)" in paragraphs
    assert [cell.text for cell in document.tables[0].rows[1].cells] == ["ภาพโปรโมต 30 ชิ้น", "1", "4,500.00", "7", "4,500.00"]
    assert "Totals" not in paragraphs and not any("grand_total" in text for text in paragraphs)


def test_short_closing_section_is_not_split_across_pages(tmp_path: Path) -> None:
    from pypdf import PdfReader

    # Sized so that, without keep-together, the heading and first line land at the
    # foot of page 1 and the contact lines spill onto page 2 (Garuda, as in CI).
    contact = ["โทร 081-234-5678", "อีเมล hello@example.com", "LINE @studio"]
    request = {
        **PROPOSAL,
        "objective": ["มีวิดีโอสั้นลง TikTok และ Instagram ทุกสัปดาห์ช่วงเปิดเมนูหน้าหนาว"],
        "scope": ["ถ่ายทำที่ร้าน 1 วัน", "ตัดต่อวิดีโอแนวตั้ง 9:16 ยาวไม่เกิน 30 วินาที 8 ตัว", "ใส่ซับไทยและเพลงประกอบที่มีสิทธิ์ใช้"],
        "deliverables": [{"name": "วิดีโอ 8 ตัว", "description": "MP4 1080x1920 พร้อมโพสต์"}, {"name": "ภาพปก 8 ภาพ", "description": "JPG 1080x1920"}],
        "timeline": [{"phase": "ถ่ายทำ", "duration": "1 วัน"}, {"phase": "ตัดต่อชุดแรก", "duration": "5 วันทำการ"}, {"phase": "แก้ไข", "duration": "2 รอบ"}],
        "line_items": [
            {"description": "ถ่ายทำนอกสถานที่ 1 วัน", "quantity": "1", "unit_price": "6000.00", "tax_rate": "7"},
            {"description": "ตัดต่อวิดีโอสั้น", "quantity": "8", "unit_price": "1200.00", "tax_rate": "7"},
            {"description": "ภาพปก", "quantity": "8", "unit_price": "200.00", "tax_rate": "7"},
        ],
        "terms": ["ชำระ 50% ก่อนวันถ่ายทำ ส่วนที่เหลือเมื่อส่งงานครบ", "แก้ไขฟรี 2 รอบ รอบต่อไปคิดตัวละ 300 บาท"],
        "prepared_by": "สตูดิโอตัวอย่าง",
        "contact": contact,
    }
    result = run_proposal_job(request, tmp_path, "pp-keep")
    assert result.status == "accepted", result.qa
    pages = [page.extract_text() for page in PdfReader(str(Path(result.manifest_path).parent / "document.pdf")).pages]
    holder = [text for text in pages if "ผู้เสนอ" in text]
    assert len(holder) == 1 and all(line in holder[0] for line in contact)


def test_published_schema_matches_model() -> None:
    assert load_proposal_request_schema() == proposal_request_schema()


def test_cli_proposal(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    request = tmp_path / "proposal.json"
    request.write_text(json.dumps(PROPOSAL, ensure_ascii=False), encoding="utf-8")
    assert main(["proposal", "--input", str(request), "--output", str(tmp_path / "out"), "--idempotency-key", "c"]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "accepted"
