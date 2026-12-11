"""Deterministic quality gates for document artifacts."""

from __future__ import annotations

import hashlib
from dataclasses import asdict, dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any
from xml.etree import ElementTree
from zipfile import ZipFile

from document_ir import ArtifactRef, DocumentIR
from pypdf import PdfReader
from pypdf.errors import PdfReadError, PdfStreamError

from .pdf_signing import ARCHIVE_TIMESTAMP_FIELD, check_signature
from .renderers import _header_lines, signature_texts, totals_lines


@dataclass(frozen=True)
class QAResult:
    status: str
    issues: list[dict[str, str]]
    page_count: int | None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _issue(code: str, message: str) -> dict[str, str]:
    return {"code": code, "message": message}


def _normalize_text(value: str) -> str:
    return " ".join(value.replace("\u00a0", " ").split())


def _critical_texts(ir: DocumentIR) -> list[str]:
    """Text both files must contain exactly as rendered: letterhead, title, header lines, totals and amount in words."""

    issuer = [ir.issuer.name, *ir.issuer.lines] if ir.issuer else []
    note = ir.credit_note or ir.debit_note
    reason = [note.reason] if note else []
    signers = [value for name, label, _ in signature_texts(ir) for value in ((name, label) if not name.startswith("(.") else (label,))]
    return [*issuer, ir.title, ir.customer_name, *_header_lines(ir), *ir.customer_lines, *reason, *totals_lines(ir), *signers]


OFFICE_NS = "{urn:schemas-microsoft-com:office:office}"


def _field_type(field: Any) -> str | None:
    value = field.get("/V")
    value = value.get_object() if hasattr(value, "get_object") else value
    return value.get("/Type") if hasattr(value, "get") else None


def _docx_root(path: Path) -> ElementTree.Element:
    with ZipFile(path) as archive:
        return ElementTree.fromstring(archive.read("word/document.xml"))


def docx_signature_lines(path: Path) -> list[tuple[str, str]]:
    """``(suggested signer, title)`` of each Word Signature Line in the DOCX."""

    return [
        (element.get(f"{OFFICE_NS}suggestedsigner", ""), element.get(f"{OFFICE_NS}suggestedsigner2", ""))
        for element in _docx_root(path).iter(f"{OFFICE_NS}signatureline")
        if element.get("issignatureline") == "t"
    ]


def _docx_text(path: Path) -> str:
    """Body text, plus the name and role drawn in each signature line picture, written as the PDF shows them."""

    text = [element.text or "" for element in _docx_root(path).iter() if element.tag.endswith("}t")]
    for signer, title in docx_signature_lines(path):
        text.extend([f"({signer})" if signer else "", title])
    return " ".join(text)


def _pdf_text(path: Path) -> tuple[int, str]:
    reader = PdfReader(str(path))
    return len(reader.pages), " ".join(page.extract_text() or "" for page in reader.pages)


def qa_document(ir: DocumentIR, artifacts: list[ArtifactRef], output_dir: str | Path) -> QAResult:
    """Verify artifact integrity and normalized totals before acceptance."""

    output_path = Path(output_dir)
    issues: list[dict[str, str]] = []
    page_count: int | None = None
    critical_texts = [_normalize_text(value) for value in _critical_texts(ir)]
    for artifact in artifacts:
        path = output_path / artifact.filename
        if not path.exists():
            issues.append(_issue("artifact_missing", artifact.filename))
            continue
        if _sha256(path) != artifact.content_hash:
            issues.append(_issue("artifact_hash_mismatch", artifact.filename))
        if path.stat().st_size != artifact.byte_size:
            issues.append(_issue("artifact_size_mismatch", artifact.filename))
        if artifact.page_count is not None:
            page_count = max(page_count or 0, artifact.page_count)
            if artifact.page_count > 10:
                issues.append(_issue("page_limit_exceeded", artifact.filename))
        try:
            if artifact.media_type == "application/vnd.openxmlformats-officedocument.wordprocessingml.document":
                extracted = _normalize_text(_docx_text(path))
                for expected in critical_texts:
                    if expected not in extracted:
                        issues.append(_issue("document_text_missing", f"{artifact.filename}: {expected}"))
                lines = len(docx_signature_lines(path))
                if lines != len(ir.signatures):
                    issues.append(_issue("signature_field_missing", f"{artifact.filename}: {lines} of {len(ir.signatures)}"))
            elif artifact.media_type == "application/pdf":
                actual_pages, raw_text = _pdf_text(path)
                if artifact.page_count != actual_pages:
                    issues.append(_issue("pdf_page_count_mismatch", artifact.filename))
                extracted = _normalize_text(raw_text)
                for expected in critical_texts:
                    if expected not in extracted:
                        issues.append(_issue("document_text_missing", f"{artifact.filename}: {expected}"))
                if ir.signatures:
                    fields = PdfReader(str(path)).get_fields() or {}
                    # A B-LTA archive time-stamp is a /Sig field too, but not a place to sign.
                    signable = [
                        name
                        for name, field in fields.items()
                        if field.get("/FT") == "/Sig" and name != ARCHIVE_TIMESTAMP_FIELD and _field_type(field) != "/DocTimeStamp"
                    ]
                    if len(signable) != len(ir.signatures):
                        issues.append(_issue("signature_field_missing", f"{artifact.filename}: {len(signable)} of {len(ir.signatures)}"))
                    for number, signature in enumerate(ir.signatures, start=1):
                        if signature.digital:
                            problem = check_signature(path, f"signature_{number}")
                            if problem:
                                issues.append(_issue("pdf_signature_invalid", f"{artifact.filename}: signature_{number} {problem}"))
        except (OSError, ValueError, TypeError, PdfReadError, PdfStreamError):
            issues.append(_issue("document_text_unreadable", artifact.filename))

    # Monetary totals arithmetic only applies to templates that publish
    # totals; templates with an empty derived_totals mapping (e.g.
    # transcript@1) inherit every artifact integrity gate above unchanged.
    if ir.derived_totals:
        if not {"subtotal", "tax_total", "grand_total"}.issubset(ir.derived_totals):
            issues.append(_issue("totals_missing", "derived_totals"))
        else:
            try:
                subtotal = Decimal(ir.derived_totals["subtotal"])
                row_total = sum(Decimal(row.cells[-1]) for section in ir.sections for table in section.tables for row in table.rows)
                if row_total != subtotal:
                    issues.append(_issue("subtotal_mismatch", "derived_totals.subtotal"))
                grand_total = Decimal(ir.derived_totals["grand_total"])
                # With a discount or deposit, VAT is on what is left after them.
                base = subtotal
                deducted = [name for name in ("discount", "deposit") if name in ir.derived_totals]
                if deducted or "net_before_tax" in ir.derived_totals:
                    if "net_before_tax" not in ir.derived_totals:
                        issues.append(_issue("totals_missing", "derived_totals.net_before_tax"))
                    else:
                        base = Decimal(ir.derived_totals["net_before_tax"])
                        if base != subtotal - sum((Decimal(ir.derived_totals[name]) for name in deducted), Decimal(0)):
                            issues.append(_issue("net_before_tax_mismatch", "derived_totals.net_before_tax"))
                if grand_total != base + Decimal(ir.derived_totals["tax_total"]):
                    issues.append(_issue("grand_total_mismatch", "derived_totals.grand_total"))
                if "original_amount" in ir.derived_totals or "corrected_amount" in ir.derived_totals:
                    if not {"original_amount", "corrected_amount"}.issubset(ir.derived_totals):
                        issues.append(_issue("totals_missing", "derived_totals.corrected_amount"))
                    elif Decimal(ir.derived_totals["corrected_amount"]) != Decimal(ir.derived_totals["original_amount"]) + (
                        subtotal if ir.debit_note is not None else -subtotal
                    ):
                        issues.append(_issue("corrected_amount_mismatch", "derived_totals.corrected_amount"))
                if "net_payable" in ir.derived_totals or "withholding_tax" in ir.derived_totals:
                    if not {"net_payable", "withholding_tax"}.issubset(ir.derived_totals):
                        issues.append(_issue("totals_missing", "derived_totals.net_payable"))
                    elif Decimal(ir.derived_totals["net_payable"]) != grand_total - Decimal(ir.derived_totals["withholding_tax"]):
                        issues.append(_issue("net_payable_mismatch", "derived_totals.net_payable"))
            except (InvalidOperation, IndexError):
                issues.append(_issue("totals_not_numeric", "derived_totals"))

    return QAResult(status="passed" if not issues else "failed", issues=issues, page_count=page_count)
