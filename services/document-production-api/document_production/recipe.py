"""The pinned, model-free invoice recipe."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any

from document_ir import (
    DocumentCreditNote,
    DocumentIR,
    DocumentIssuer,
    DocumentRequest,
    DocumentRow,
    DocumentSection,
    DocumentSignature,
    DocumentTable,
    ValidationIssue,
    validate_request,
)

MONEY = Decimal("0.01")
RECIPE_ID = "invoice-v1"
QUOTATION_RECIPE_ID = "quotation-v1"
CREDIT_NOTE_RECIPE_ID = "credit-note-v1"
DEBIT_NOTE_RECIPE_ID = "debit-note-v1"
RECIPE_IDS = {"invoice": RECIPE_ID, "quotation": QUOTATION_RECIPE_ID, "credit-note": CREDIT_NOTE_RECIPE_ID, "debit-note": DEBIT_NOTE_RECIPE_ID}
_THAI_COLUMNS = ["รายการ", "จำนวน", "ราคาต่อหน่วย", "ภาษี %", "จำนวนเงิน"]
_ITEM_LABELS = {
    "default": ("Items", ["Description", "Qty", "Unit price", "Tax %", "Line total"]),
    "invoice-th": ("รายการที่เรียกเก็บ", _THAI_COLUMNS),
    "quotation-th": ("รายการเสนอราคา", _THAI_COLUMNS),
    "credit-note-th": ("รายการที่ลดหนี้", _THAI_COLUMNS),
    "credit-note-default": ("Credited items", ["Description", "Qty", "Unit price", "Tax %", "Line total"]),
    "debit-note-th": ("รายการที่เพิ่มหนี้", _THAI_COLUMNS),
    "debit-note-default": ("Added items", ["Description", "Qty", "Unit price", "Tax %", "Line total"]),
}
_CREDIT_REASON_HEADINGS = {"default": "Reason for this credit note", "th": "เหตุผลที่ลดหนี้"}
_DEBIT_REASON_HEADINGS = {"default": "Reason for this debit note", "th": "เหตุผลที่เพิ่มหนี้"}
_NOTES_HEADINGS = {"default": "Notes", "th": "หมายเหตุ"}
# Shown in place of the number on a draft that has none yet.
_DRAFT_NUMBER = {"default": "DRAFT", "th": "ร่าง"}
# (tax ID label, branch label) for the letterhead.
_ISSUER_LABELS = {"default": ("Tax ID", "Branch"), "th": ("เลขประจำตัวผู้เสียภาษี", "สาขา")}


class RequestValidationError(ValueError):
    """Raised when a structured request cannot enter a deterministic recipe."""

    def __init__(self, issues: Sequence[ValidationIssue]) -> None:
        self.issues = list(issues)
        codes = ", ".join(issue.code for issue in self.issues)
        super().__init__(f"request validation failed: {codes}")


def _money(value: Decimal) -> Decimal:
    return value.quantize(MONEY, rounding=ROUND_HALF_UP)


def _money_text(value: Decimal) -> str:
    return f"{_money(value):.2f}"


def _tax_line(tax_id: str | None, branch: str | None, thai: bool) -> list[str]:
    """``เลขประจำตัวผู้เสียภาษี: … (สาขา)``, or the branch alone when there is no tax ID."""

    tax_label, branch_label = _ISSUER_LABELS["th" if thai else "default"]
    if tax_id:
        return [f"{tax_label}: {tax_id}" + (f" ({branch})" if branch else "")]
    if branch:
        return [f"{branch_label}: {branch}"]
    return []


def _issuer(parsed: DocumentRequest, thai: bool, image_root: str | Path | None, assumptions: dict[str, str]) -> DocumentIssuer | None:
    """Letterhead lines as printed: address, tax ID with branch, then the contacts on one line."""

    issuer = parsed.issuer
    if issuer is None:
        return None
    lines = [*issuer.address, *_tax_line(issuer.tax_id, issuer.branch, thai)]
    if issuer.contact:
        lines.append(" · ".join(issuer.contact))
    logo = None
    if issuer.logo is not None:
        if image_root is None:
            assumptions["issuer_logo"] = "not embedded: no image folder was given"
        else:
            from .images import resolve_logo  # images imports this module

            logo = resolve_logo(issuer.logo, image_root)
    return DocumentIssuer(name=issuer.name, lines=lines, logo=logo)


def _deductions(parsed: DocumentRequest, subtotal: Decimal, thai: bool) -> tuple[dict[str, Decimal], dict[str, str]]:
    """``{"discount": …, "deposit": …}`` taken off before VAT, and the labels that say more than the standard ones."""

    amounts: dict[str, Decimal] = {}
    labels: dict[str, str] = {}
    if parsed.discount is not None or parsed.deposit is not None:
        # The item total is no longer the amount before VAT, so it gets a plainer name.
        labels["subtotal"] = "รวมเงิน" if thai else "Item total"
    discount = parsed.discount
    if discount is not None:
        if discount.percent is not None:
            amounts["discount"] = _money(subtotal * discount.percent / Decimal(100))
            labels["discount"] = f"ส่วนลด {discount.percent:g}%" if thai else f"Discount {discount.percent:g}%"
        elif discount.amount is not None:
            amounts["discount"] = _money(discount.amount)
    deposit = parsed.deposit
    if deposit is not None:
        amounts["deposit"] = _money(deposit.amount)
        if deposit.reference:
            labels["deposit"] = f"หักเงินมัดจำ ({deposit.reference})" if thai else f"Less deposit ({deposit.reference})"
    return amounts, labels


def credited_amount(request: DocumentRequest) -> Decimal:
    """What a credit note takes off (or a debit note adds): its line items before VAT, rounded line by line as on the document."""

    return _money(sum((_money(item.quantity * item.unit_price) for item in request.line_items), Decimal(0)))


def build_document_ir(request: Mapping[str, Any] | DocumentRequest, *, image_root: str | Path | None = None) -> DocumentIR:
    """Normalize and calculate a request without model calls or side effects.

    ``image_root`` is the folder holding the issuer's logo; without it the logo
    is left out and the IR records that in ``assumptions``.
    """

    parsed = request if isinstance(request, DocumentRequest) else DocumentRequest.model_validate(request)
    issues = validate_request(parsed)
    if not issues and parsed.document_id is None and parsed.status != "draft":
        issues.append(ValidationIssue(code="document_number_not_assigned", path="numbering",
                                      message="numbering is assigned by the job runner (render); build_document_ir needs document_id"))
    if parsed.template_id not in RECIPE_IDS or parsed.template_version != "1":
        issues.append(ValidationIssue(code="unsupported_template", path="template_id", message="only invoice@1, quotation@1, credit-note@1 and debit-note@1 are supported"))
    if issues:
        raise RequestValidationError(issues)

    rows: list[DocumentRow] = []
    subtotal = Decimal(0)
    tax_total = Decimal(0)
    for item in parsed.line_items:
        line_subtotal = _money(item.quantity * item.unit_price)
        line_tax = _money(line_subtotal * item.tax_rate / Decimal(100))
        subtotal += line_subtotal
        tax_total += line_tax
        rows.append(DocumentRow(cells=[
            item.description,
            str(item.quantity),
            _money_text(item.unit_price),
            f"{item.tax_rate:g}",
            _money_text(line_subtotal),
        ]))

    subtotal = _money(subtotal)
    tax_total = _money(tax_total)
    thai = parsed.locale.lower().startswith("th")
    deductions, total_labels = _deductions(parsed, subtotal, thai)
    # VAT and withholding are taken from what is left after the discount and deposit.
    base = subtotal - sum(deductions.values(), Decimal(0))
    if deductions:
        if base < 0:
            raise RequestValidationError([ValidationIssue(code="deductions_exceed_subtotal", path="discount",
                                                          message="the discount and deposit add up to more than the item total")])
        # One tax rate on every item (checked by validate_request).
        tax_total = _money(base * parsed.line_items[0].tax_rate / Decimal(100))
    grand_total = _money(base + tax_total)
    # th-* locales get Thai section and column labels; other locales keep English.
    heading, headers = _ITEM_LABELS.get(f"{parsed.template_id}-{'th' if thai else 'default'}", _ITEM_LABELS["default"])
    sections = [DocumentSection(heading=heading, tables=[DocumentTable(headers=list(headers), rows=rows)])]
    # Notes get their own section after the items, so the renderers place them
    # below the totals block (which follows the last section with a table).
    if parsed.notes:
        sections.append(DocumentSection(heading=_NOTES_HEADINGS["th" if thai else "default"], paragraphs=[parsed.notes]))
    derived_totals = {"subtotal": _money_text(subtotal)}
    if deductions:
        derived_totals.update({name: _money_text(value) for name, value in deductions.items()})
        derived_totals["net_before_tax"] = _money_text(base)
    derived_totals.update({"tax_total": _money_text(tax_total), "grand_total": _money_text(grand_total)})
    assumptions = {
        "calculation": "decimal-half-up-v1",
        "model_calls": "0",
        "recipe": RECIPE_IDS[parsed.template_id],
    }
    if parsed.withholding_tax_rate is not None:
        # Thai withholding tax is taken from the amount before VAT.
        withholding = _money(base * parsed.withholding_tax_rate / Decimal(100))
        derived_totals["withholding_tax"] = _money_text(withholding)
        derived_totals["net_payable"] = _money_text(grand_total - withholding)
        assumptions["withholding_tax_rate"] = f"{parsed.withholding_tax_rate:g}"
    credit_note = None
    if parsed.credit_note is not None:
        credit = parsed.credit_note
        original = _money(credit.original_amount)
        if subtotal > original:
            raise RequestValidationError([ValidationIssue(
                code="credit_exceeds_original", path="line_items",
                message="the credited items add up to more than the original invoice's value before VAT")])
        # §86/10 order: original value, correct value, difference, VAT on the difference, total credited.
        derived_totals = {
            "original_amount": _money_text(original),
            "corrected_amount": _money_text(original - subtotal),
            **derived_totals,
        }
        sections.insert(0, DocumentSection(heading=_CREDIT_REASON_HEADINGS["th" if thai else "default"], paragraphs=[credit.reason]))
        credit_note = DocumentCreditNote(original_document_id=credit.original_document_id,
                                         original_issue_date=credit.original_issue_date, reason=credit.reason)
    debit_note = None
    if parsed.debit_note is not None:
        debit = parsed.debit_note
        original = _money(debit.original_amount)
        # §86/9 order: original value, correct value, difference, VAT on the difference, total added.
        derived_totals = {
            "original_amount": _money_text(original),
            "corrected_amount": _money_text(original + subtotal),
            **derived_totals,
        }
        sections.insert(0, DocumentSection(heading=_DEBIT_REASON_HEADINGS["th" if thai else "default"], paragraphs=[debit.reason]))
        debit_note = DocumentCreditNote(original_document_id=debit.original_document_id,
                                        original_issue_date=debit.original_issue_date, reason=debit.reason)
    issuer = _issuer(parsed, thai, image_root, assumptions)
    document_id = parsed.document_id or _DRAFT_NUMBER["th" if thai else "default"]
    return DocumentIR(
        document_id=document_id,
        template_ref=f"{parsed.template_id}@{parsed.template_version}",
        locale=parsed.locale,
        currency=parsed.currency,
        title=parsed.title,
        customer_name=parsed.customer_name,
        issue_date=parsed.issue_date,
        sections=sections,
        derived_totals=derived_totals,
        source_refs=[f"request:{document_id}"],
        assumptions=assumptions,
        issuer=issuer,
        customer_lines=[*parsed.customer_address, *_tax_line(parsed.customer_tax_id, parsed.customer_branch, thai)],
        status=parsed.status,
        void_reason=parsed.void_reason,
        credit_note=credit_note,
        debit_note=debit_note,
        total_labels=total_labels,
        signatures=[DocumentSignature(label=signature.label, name=signature.name, digital=signature.digital) for signature in parsed.signatures],
    )
