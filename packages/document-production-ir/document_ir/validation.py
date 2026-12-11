"""Pure validation for structured Documents V1A requests."""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal
from typing import Any

from pydantic import ValidationError

from .models import DocumentRequest, ValidationIssue

SUPPORTED_CURRENCIES = frozenset({"THB", "USD", "EUR"})
MAX_LINE_ITEMS = 100
# Highest Thai withholding tax rate (1, 2, 3, 5, 10 and 15 % are in use).
MAX_WITHHOLDING_RATE = Decimal(15)


def _issue(code: str, path: str, message: str) -> ValidationIssue:
    return ValidationIssue(code=code, path=path, message=message)


def thai_tax_id_valid(digits: str) -> bool:
    """Check digit of a 13-digit Thai tax ID: weights 13..2 on the first 12 digits."""

    if len(digits) != 13 or not digits.isdigit():
        return False
    total = sum(int(digit) * (13 - index) for index, digit in enumerate(digits[:12]))
    return (11 - total % 11) % 10 == int(digits[12])


CREDIT_NOTE_TEMPLATE = "credit-note"
DEBIT_NOTE_TEMPLATE = "debit-note"
# template id -> (request field, word the Thai title must contain, English word, what the note does)
_NOTES = {
    CREDIT_NOTE_TEMPLATE: ("credit_note", "ใบลดหนี้", "credit note"),
    DEBIT_NOTE_TEMPLATE: ("debit_note", "ใบเพิ่มหนี้", "debit note"),
}


def _note_issues(parsed: DocumentRequest) -> list[ValidationIssue]:
    """§86/10 and §86/9: a credit or debit note names the original tax invoice, its date, its value and the reason, and says what it is."""

    issues: list[ValidationIssue] = []
    for template, (field, thai_word, english_word) in _NOTES.items():
        note = getattr(parsed, field)
        kind = english_word.replace(" ", "_")
        if parsed.template_id != template:
            if note is not None:
                issues.append(_issue(f"{kind}_not_allowed", field, f"{field} is only for template {template}"))
            continue
        if note is None:
            issues.append(_issue(f"{kind}_required", field,
                                 "name the original tax invoice (number, date, value before VAT) and the reason"))
        else:
            if note.original_amount <= 0:
                issues.append(_issue(f"{kind}_original_amount_invalid", f"{field}.original_amount",
                                     "original_amount is the original invoice's value before VAT and must be above 0"))
            if note.original_issue_date > parsed.issue_date:
                issues.append(_issue(f"original_after_{kind}", f"{field}.original_issue_date",
                                     f"the original tax invoice cannot be dated after the {english_word}"))
            if parsed.document_id and note.original_document_id == parsed.document_id:
                issues.append(_issue(f"{kind}_references_itself", f"{field}.original_document_id",
                                     f"a {english_word} needs its own number, not the original invoice's"))
        if parsed.withholding_tax_rate is not None:
            issues.append(_issue(f"withholding_not_for_{kind}", "withholding_tax_rate", f"a {english_word} carries no withholding tax"))
        thai = parsed.locale.lower().startswith("th")
        word = thai_word if thai else english_word
        if parsed.title and word not in (parsed.title if thai else parsed.title.casefold()):
            issues.append(_issue(f"{kind}_title", "title", f"the title must say {word}"))
    return issues


def _deduction_issues(parsed: DocumentRequest) -> list[ValidationIssue]:
    """Discount (invoice, quotation) and deposit (invoice) come off the item total before VAT, at one tax rate."""

    issues: list[ValidationIssue] = []
    discount, deposit = parsed.discount, parsed.deposit
    if discount is not None:
        if parsed.template_id not in ("invoice", "quotation"):
            issues.append(_issue("discount_not_allowed", "discount", "a discount is only for invoices and quotations"))
        if (discount.amount is None) == (discount.percent is None):
            issues.append(_issue("discount_amount_or_percent", "discount", "set discount.amount or discount.percent, not both"))
        elif discount.amount is not None and discount.amount <= 0:
            issues.append(_issue("discount_out_of_range", "discount.amount", "discount.amount must be above 0"))
        elif discount.percent is not None and not Decimal(0) < discount.percent <= Decimal(100):
            issues.append(_issue("discount_out_of_range", "discount.percent", "discount.percent must be above 0 and at most 100"))
    if deposit is not None:
        if parsed.template_id != "invoice":
            issues.append(_issue("deposit_not_allowed", "deposit", "a deposit is only taken off an invoice"))
        if deposit.amount <= 0:
            issues.append(_issue("deposit_out_of_range", "deposit.amount", "deposit.amount must be above 0"))
    if (discount is not None or deposit is not None) and len({item.tax_rate for item in parsed.line_items}) > 1:
        issues.append(_issue("deductions_need_one_tax_rate", "line_items",
                             "a discount or deposit needs every line item at the same tax rate"))
    return issues


def validate_request(request: Mapping[str, Any] | DocumentRequest) -> list[ValidationIssue]:
    """Return stable, actionable issues without mutating the supplied value."""

    issues: list[ValidationIssue] = []
    if isinstance(request, DocumentRequest):
        parsed = request
    else:
        try:
            parsed = DocumentRequest.model_validate(request)
        except ValidationError as exc:
            for error in exc.errors():
                path = ".".join(str(part) for part in error["loc"]) or "$"
                issues.append(_issue("invalid_request", path, error["msg"]))
            return issues

    if parsed.schema_version != "document-request.v1":
        issues.append(_issue("unsupported_schema_version", "schema_version", "schema_version must be document-request.v1"))
    if not parsed.template_id:
        issues.append(_issue("template_id_required", "template_id", "template_id is required"))
    if not parsed.template_version:
        issues.append(_issue("template_version_required", "template_version", "template_version is required"))
    if parsed.document_id is not None and parsed.numbering is not None:
        issues.append(_issue("document_id_and_numbering", "numbering", "set document_id or numbering, not both"))
    elif parsed.status == "void" and not parsed.document_id:
        issues.append(_issue("void_needs_document_id", "document_id", "a void request names the issued document_id it cancels"))
    elif not parsed.document_id and parsed.numbering is None and parsed.status != "draft":
        issues.append(_issue("document_id_required", "document_id", "document_id is required (or set numbering to have one assigned)"))
    if parsed.status == "void" and not parsed.void_reason:
        issues.append(_issue("void_reason_required", "void_reason", "say why the document is cancelled"))
    elif parsed.status != "void" and parsed.void_reason is not None:
        issues.append(_issue("void_reason_without_void", "void_reason", "void_reason is only for status void"))
    if not parsed.title:
        issues.append(_issue("title_required", "title", "title is required"))
    issues.extend(_note_issues(parsed))
    issues.extend(_deduction_issues(parsed))
    if not parsed.customer_name:
        issues.append(_issue("customer_name_required", "customer_name", "customer_name is required"))
    if parsed.currency not in SUPPORTED_CURRENCIES:
        issues.append(_issue("unsupported_currency", "currency", "currency must be THB, USD, or EUR"))
    if len(parsed.line_items) > MAX_LINE_ITEMS:
        issues.append(_issue("line_item_limit_exceeded", "line_items", "line_items cannot exceed 100 items"))
    if not parsed.line_items:
        issues.append(_issue("line_items_required", "line_items", "at least one line item is required"))

    tax_ids = {"issuer.tax_id": parsed.issuer.tax_id if parsed.issuer else None, "customer_tax_id": parsed.customer_tax_id}
    for path, tax_id in tax_ids.items():
        if tax_id is None:
            continue
        digits = "".join(char for char in tax_id if char not in " -")
        # Only 13-digit values are treated as Thai tax IDs; other formats pass as written.
        if len(digits) == 13 and digits.isdigit() and not thai_tax_id_valid(digits):
            code = f"{path.replace('.', '_')}_invalid"
            issues.append(_issue(code, path, "this 13-digit Thai tax ID fails its check digit; check it for a typo"))

    rate = parsed.withholding_tax_rate
    if rate is not None and not Decimal(0) < rate <= MAX_WITHHOLDING_RATE:
        issues.append(_issue("withholding_tax_rate_out_of_range", "withholding_tax_rate", "withholding_tax_rate must be above 0 and at most 15"))

    for index, item in enumerate(parsed.line_items):
        prefix = f"line_items[{index}]"
        if not item.description:
            issues.append(_issue("line_item_description_required", f"{prefix}.description", "description is required"))
        if item.quantity <= 0:
            issues.append(_issue("quantity_must_be_positive", f"{prefix}.quantity", "quantity must be greater than zero"))
        if item.unit_price < 0:
            issues.append(_issue("unit_price_must_not_be_negative", f"{prefix}.unit_price", "unit_price cannot be negative"))
        if item.tax_rate < 0 or item.tax_rate > 100:
            issues.append(_issue("tax_rate_out_of_range", f"{prefix}.tax_rate", "tax_rate must be between 0 and 100"))
    return issues
