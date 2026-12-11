"""Manual-reproduction guide for Documents: how to build the same file in Microsoft Word.

The steps mirror :func:`document_production.renderers._render_docx` exactly
(margins, accent colour, letterhead, heading levels, header lines, ``Table Grid`` tables with an
accent header row, 6.3-inch images, right-aligned Totals block after the priced table), so a
person following them by hand gets the same structure and look as ``document.docx``; the totals
are copied from the engine, never recalculated.
"""

from __future__ import annotations

from pathlib import Path

from document_ir import DocumentIR
from production_trace import ManualGuide

from .renderers import (
    ACCENT_HEX,
    DOCX_FONT,
    DOCX_SIDE_MARGIN_INCHES,
    ISSUER_LINE_PT,
    ISSUER_LINE_SPACING,
    ISSUER_NAME_PT,
    LOGO_HEIGHT_MM,
    LOGO_MAX_WIDTH_MM,
    MUTED_HEX,
    RULE_HEX,
    TINT_HEX,
    _footer_label,
    _header_lines,
    amount_due_index,
    display_cell,
    numeric_columns,
    signature_texts,
    split_label,
    totals_after_section,
    totals_heading,
    totals_lines,
)


def build_word_guide(ir: DocumentIR) -> ManualGuide:
    """Translate a validated DocumentIR into numbered Word steps and a layer map."""

    guide = ManualGuide(
        program="Microsoft Word",
        program_version="365",
        alternatives=["LibreOffice Writer", "Google Docs"],
        title=ir.title,
        summary="ทำตามขั้นตอนนี้ใน Word จะได้โครงเอกสารเหมือน `document.docx` ที่เครื่องมือสร้าง; จากนั้น Export เป็น PDF",
        setup=[
            "เปิด Microsoft Word ▸ `File ▸ New ▸ Blank document`",
            f"ติดตั้งฟอนต์ {DOCX_FONT} (Google Fonts) ถ้ายังไม่มี; ไม่มีก็ใช้ TH Sarabun New แทนได้",
        ],
    )
    guide.step(
        "ตั้งฟอนต์ของสไตล์ Normal (ทั้ง Latin text และ Complex scripts)",
        tool="Home ▸ Styles ▸ Normal ▸ Modify… ▸ Format ▸ Font…",
        value=DOCX_FONT,
        section="ตั้งค่าหน้า",
    )
    guide.step(
        "ตั้งสีและขนาดของสไตล์ Title (24 pt) และ Heading 1 (14 pt): ตัวหนา สีเดียวกันทั้งคู่ รวมเส้นใต้ Title",
        tool="Home ▸ Styles ▸ (คลิกขวา) Modify… ▸ Format ▸ Font… / Border…",
        value=f"#{ACCENT_HEX}",
        section="ตั้งค่าหน้า",
    )
    guide.step("ตั้งระยะขอบบน-ล่าง", tool="Layout ▸ Margins ▸ Custom Margins…", target="Top / Bottom", value='0.7"', section="ตั้งค่าหน้า")
    guide.step(
        "ตั้งระยะขอบซ้าย-ขวา (ในหน้าต่างเดียวกัน)",
        tool="Layout ▸ Margins ▸ Custom Margins…",
        target="Left / Right",
        value=f'{DOCX_SIDE_MARGIN_INCHES}"',
        section="ตั้งค่าหน้า",
    )
    guide.step("ตั้งขนาดกระดาษ", tool="Layout ▸ Size", value="A4", section="ตั้งค่าหน้า")
    footer_label = _footer_label(ir)
    guide.layer("Footer", "Footer (right aligned)", content=f"{footer_label}<PAGE>", position="ท้ายทุกหน้า ชิดขวา")
    guide.step("เปิดส่วนท้ายกระดาษ", tool="Insert ▸ Footer ▸ Edit Footer", section="ตั้งค่าหน้า")
    guide.step("พิมพ์ข้อความนำหน้าเลขหน้า แล้วจัดชิดขวา (Ctrl+R)", tool="Home ▸ Paragraph ▸ Align Right", value=footer_label, section="ตั้งค่าหน้า")
    guide.step("แทรกเลขหน้า ณ ตำแหน่งเคอร์เซอร์", tool="Insert ▸ Page Number ▸ Current Position ▸ Plain Number", section="ตั้งค่าหน้า")
    guide.step("ปิดส่วนท้าย", tool="Header & Footer ▸ Close Header and Footer", section="ตั้งค่าหน้า")

    if ir.issuer is not None:
        issuer = ir.issuer
        guide.layer("หัวจดหมาย (ผู้ออกเอกสาร)", "Normal paragraphs", content=" / ".join([issuer.name, *issuer.lines]), position="บนสุด เหนือชื่อเอกสาร")
        if issuer.logo is not None:
            guide.step(
                f"แทรกโลโก้ แล้วตั้งความสูง {LOGO_HEIGHT_MM:g} มม. โดยล็อกสัดส่วนไว้ (ถ้ากว้างเกิน {LOGO_MAX_WIDTH_MM:g} มม. ให้ตั้งความกว้าง {LOGO_MAX_WIDTH_MM:g} มม. แทน)",
                tool="Insert ▸ Pictures ▸ This Device… แล้ว Picture Format ▸ Size",
                value=Path(issuer.logo.path).name,
                section="หัวจดหมาย",
            )
        guide.step(
            f"พิมพ์ชื่อผู้ออกเอกสาร ตัวหนา {ISSUER_NAME_PT} pt (สไตล์ Normal, ระยะบรรทัด {ISSUER_LINE_SPACING:g}, ระยะหลังย่อหน้า 0 pt)",
            tool="Home ▸ Font ▸ Bold / Font Size",
            target="บรรทัดแรก" if issuer.logo is None else "บรรทัดถัดจากโลโก้",
            value=issuer.name,
            section="หัวจดหมาย",
        )
        for number, line in enumerate(issuer.lines, start=1):
            after = "12 pt" if number == len(issuer.lines) else "0 pt"
            guide.step(
                f"กด Enter แล้วพิมพ์รายละเอียดผู้ออกเอกสาร: {ISSUER_LINE_PT} pt สีเทา #{MUTED_HEX}, ระยะบรรทัด {ISSUER_LINE_SPACING:g}, ระยะหลังย่อหน้า {after}",
                tool="Home ▸ Font ▸ Font Size / Font Color",
                value=line,
                section="หัวจดหมาย",
            )
    guide.layer("ชื่อเอกสาร", "Title (Heading 0)", content=ir.title, position="บนสุด" if ir.issuer is None else "ใต้หัวจดหมาย")
    guide.step(
        "พิมพ์ชื่อเอกสาร แล้วเลือกสไตล์ Title",
        tool="Home ▸ Styles ▸ Title",
        target="บรรทัดแรก" if ir.issuer is None else "บรรทัดถัดจากหัวจดหมาย",
        value=ir.title,
        section="หัวเอกสาร",
    )
    for index, line in enumerate(_header_lines(ir)):
        label, _ = split_label(line)
        guide.layer("บรรทัดหัวเอกสาร", "Normal paragraph", content=line)
        guide.step(
            f"กด Enter แล้วพิมพ์บรรทัดหัวเอกสาร (สไตล์ Normal): ป้าย {label} สีเทา #{MUTED_HEX}, ค่าที่ตามมาตัวหนา",
            tool="Home ▸ Styles ▸ Normal",
            value=line,
            section="หัวเอกสาร",
        )
        if index == 0:
            for number, detail in enumerate(ir.customer_lines, start=1):
                after = "8 pt" if number == len(ir.customer_lines) else "0 pt"
                guide.layer("รายละเอียดลูกค้า", "Normal paragraph (9 pt, สีเทา)", content=detail)
                guide.step(
                    f"กด Enter แล้วพิมพ์รายละเอียดลูกค้า: {ISSUER_LINE_PT} pt สีเทา #{MUTED_HEX}, ระยะบรรทัด {ISSUER_LINE_SPACING:g}, ระยะหลังย่อหน้า {after}",
                    tool="Home ▸ Font ▸ Font Size / Font Color",
                    value=detail,
                    section="หัวเอกสาร",
                )

    totals_at = totals_after_section(ir) if ir.derived_totals else None

    def add_totals() -> None:
        heading = totals_heading(ir)
        guide.layer(heading, "Heading 1 + right-aligned paragraphs", content=", ".join(ir.derived_totals))
        guide.step(f"พิมพ์หัวข้อ {heading} แล้วเลือก Heading 1", tool="Home ▸ Styles ▸ Heading 1", value=heading, section="ยอดรวม")
        due = amount_due_index(ir)
        for number, line in enumerate(totals_lines(ir)):
            guide.step("พิมพ์ยอดตามที่เครื่องมือคำนวณ (อย่าคำนวณใหม่เอง) แล้วจัดชิดขวา (Ctrl+R)", value=line, section="ยอดรวม")
            if number == due:
                guide.step(
                    "ทำบรรทัดยอดที่ต้องจ่ายให้เด่น: ตัวหนา 13 pt สีหลัก, พื้นสีอ่อน และเส้นบนสีหลัก",
                    tool="Home ▸ Font / Home ▸ Paragraph ▸ Borders ▸ Borders and Shading…",
                    value=f"ตัวอักษร #{ACCENT_HEX}, พื้น #{TINT_HEX}, เส้นบน #{ACCENT_HEX} 1 pt",
                    section="ยอดรวม",
                )
            elif number > due:
                guide.step("ทำบรรทัดนี้ให้เล็กลงเป็นสีเทา", tool="Home ▸ Font", value=f"9 pt, #{MUTED_HEX}", section="ยอดรวม")

    if totals_at == -1:
        add_totals()
    for index, section in enumerate(ir.sections, start=1):
        label = f"ส่วนที่ {index}: {section.heading}"
        guide.layer(section.heading, "Heading 1", content=f"{len(section.paragraphs)} ย่อหน้า, {len(section.tables)} ตาราง, {len(section.images)} รูป")
        guide.step("พิมพ์หัวข้อส่วน แล้วเลือก Heading 1", tool="Home ▸ Styles ▸ Heading 1", value=section.heading, section=label)
        for paragraph in section.paragraphs:
            guide.step("พิมพ์ย่อหน้า (สไตล์ Normal)", tool="Home ▸ Styles ▸ Normal", value=paragraph, section=label)
        for table in section.tables:
            rows = len(table.rows) + 1
            guide.layer(f"ตาราง {section.heading}", "Table (Table Grid, หัวตารางสีหลัก)", content=f"{len(table.headers)} คอลัมน์ × {rows} แถว")
            guide.step(
                "แทรกตาราง",
                tool="Insert ▸ Table ▸ Insert Table…",
                value=f"Number of columns = {len(table.headers)}, Number of rows = {rows}",
                section=label,
            )
            guide.step("เลือกสไตล์ตาราง", tool="Table Design ▸ Table Styles ▸ Table Grid", target="ตารางที่เพิ่งแทรก", section=label)
            guide.step("พิมพ์หัวคอลัมน์ในแถวแรก (กด Tab เพื่อไปช่องถัดไป)", target="แถว 1", value=" | ".join(table.headers), section=label)
            shown = [[display_cell(ir, value) for value in row.cells] for row in table.rows]
            for row_number, cells in enumerate(shown, start=2):
                guide.step(f"พิมพ์ข้อมูลแถว {row_number}", target=f"แถว {row_number}", value=" | ".join(cells), section=label)
            guide.step(
                "ใส่สีพื้นแถวหัวตาราง ตัวอักษรขาวตัวหนา และให้แถวนี้ซ้ำทุกหน้า",
                tool="Table Design ▸ Shading / Layout ▸ Repeat Header Rows",
                target="แถว 1",
                value=f"#{ACCENT_HEX}",
                section=label,
            )
            guide.step(
                "เหลือเฉพาะเส้นแนวนอนสีเทาอ่อน (ลบเส้นซ้าย ขวา และเส้นแนวตั้งด้านใน)",
                tool="Table Design ▸ Borders ▸ Borders and Shading…",
                value=f"#{RULE_HEX}, ½ pt",
                section=label,
            )
            right = sorted(numeric_columns(shown))
            if right:
                guide.step(
                    "จัดคอลัมน์ตัวเลขชิดขวา (รวมหัวคอลัมน์)",
                    tool="Layout ▸ Alignment ▸ Align Top Right",
                    target=", ".join(table.headers[index] for index in right if index < len(table.headers)),
                    section=label,
                )
        for image in section.images:
            guide.layer("รูปภาพ", "Inline picture", content=image.path.split("/")[-1], position='กว้าง 6.3"')
            guide.step("แทรกรูป", tool="Insert ▸ Pictures ▸ This Device…", value=image.path.split("/")[-1], section=label)
            guide.step("ตั้งความกว้างรูป (ล็อกสัดส่วน)", tool="Picture Format ▸ Size ▸ Width", value='6.3"', section=label)
            if image.caption:
                guide.step("พิมพ์คำบรรยายใต้รูป (สไตล์ Normal)", value=image.caption, section=label)
        if index - 1 == totals_at:
            add_totals()

    if ir.signatures:
        texts = signature_texts(ir)
        guide.layer("ช่องลงนาม", "Table ไม่มีเส้น + Signature Line ของ Word", content=", ".join(label for _, label, _ in texts), position="ท้ายเอกสาร")
        guide.step(
            "แทรกตารางไม่มีเส้น 1 แถว ช่องละหนึ่งผู้ลงนาม",
            tool="Insert ▸ Table ▸ Insert Table… / Table Design ▸ Borders ▸ No Border",
            value=f"Number of columns = {len(texts)}, Number of rows = 1",
            section="ช่องลงนาม",
        )
        for signature, (_, label, date_line) in zip(ir.signatures, texts):
            guide.step(
                "ในช่องของผู้ลงนาม แทรกเส้นลงนามของ Word ใส่ชื่อและตำแหน่ง ติ๊กไม่แสดงวันที่ แล้วกด OK",
                tool="Insert ▸ Text ▸ Signature Line",
                target=label,
                value=f"Suggested signer = {signature.name or '(เว้นว่าง)'} / Suggested signer's title = {label}",
                section="ช่องลงนาม",
            )
            guide.step(
                "ใต้เส้นลงนาม พิมพ์บรรทัดวันที่ จัดกึ่งกลาง (Ctrl+E) ตัวเล็ก 9 pt",
                target=label,
                value=date_line,
                section="ช่องลงนาม",
            )
        guide.step(
            "เซ็นดิจิทัลใน Word: ดับเบิลคลิกเส้นลงนาม แล้วเลือกรูปลายเซ็นหรือพิมพ์ชื่อ (ต้องมีใบรับรองดิจิทัล)",
            tool="ดับเบิลคลิกเส้นลงนาม ▸ Sign",
            section="ช่องลงนาม",
        )
    guide.step("บันทึกเป็น Word", tool="File ▸ Save As", value="document.docx", section="บันทึกและส่งออก")
    guide.step("ส่งออก PDF", tool="File ▸ Export ▸ Create PDF/XPS", value="document.pdf", section="บันทึกและส่งออก")
    for number, signature in enumerate(ir.signatures, start=1):
        if signature.digital:
            guide.step(
                "เปิด PDF ใน Acrobat แล้วเซ็นดิจิทัลในช่องของผู้ลงนามด้วยใบรับรองของบริษัท แล้วบันทึก",
                tool="Acrobat ▸ All tools ▸ Use a certificate ▸ Digitally sign",
                target=signature.label,
                value=f"ช่อง signature_{number}",
                section="บันทึกและส่งออก",
            )
            guide.step(
                "ให้ตรวจลายเซ็นได้อีกหลายปี (LTV): คลิกขวาที่ลายเซ็น เพิ่มข้อมูลตรวจสอบ แล้วบันทึก",
                tool="คลิกขวาที่ลายเซ็น ▸ Add Verification Information",
                target=signature.label,
                section="บันทึกและส่งออก",
            )
    guide.checks = [
        f"มี {len(ir.sections)} หัวข้อระดับ Heading 1" + (f" + {totals_heading(ir)}" if ir.derived_totals else ""),
        "ตัวเลขทุกตัวตรงกับ `document.docx` ที่เครื่องมือสร้าง (เปิดคู่กันแล้วเทียบ)",
        "ภาษาไทยไม่มีสี่เหลี่ยม/ตัวอักษรเพี้ยนใน PDF",
    ]
    guide.estimated_minutes = round(5 + 0.5 * len(guide.steps), 1)
    return guide


__all__ = ["build_word_guide"]
