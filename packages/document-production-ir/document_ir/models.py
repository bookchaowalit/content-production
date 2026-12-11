"""Pydantic models for the deterministic Documents V1A contract."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SerializerFunctionWrapHandler,
    WithJsonSchema,
    field_validator,
    model_serializer,
    model_validator,
)

# The published request contracts advertise decimals as a JSON number or a
# plain decimal string. Pin that shape explicitly instead of inheriting
# whatever pydantic emits for ``Decimal`` (pydantic 2.14 dropped the string
# ``pattern``), so the committed schemas stay stable across pydantic releases.
DECIMAL_STRING_PATTERN = r"^(?!^[-+.]*$)[+-]?0*\d*\.?\d*$"
DecimalInput = Annotated[
    Decimal,
    WithJsonSchema(
        {"anyOf": [{"type": "number"}, {"type": "string", "pattern": DECIMAL_STRING_PATTERN}]},
        mode="validation",
    ),
]


class ContractModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class LineItemInput(ContractModel):
    description: str
    quantity: DecimalInput
    unit_price: DecimalInput
    tax_rate: DecimalInput = Decimal(0)

    @field_validator("quantity", "unit_price", "tax_rate", mode="before")
    @classmethod
    def parse_decimal(cls, value: Any) -> Decimal:
        return Decimal(str(value))


IssuerText = Annotated[str, Field(min_length=1, max_length=200)]


class IssuerLogoInput(ContractModel):
    """A PNG/JPEG logo in the caller's image folder, checked by sha256 and size before it is embedded."""

    name: str = Field(min_length=1, max_length=255, pattern=r"^[^/\\:]+$")
    media_type: Literal["image/png", "image/jpeg"]
    content_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    byte_size: int = Field(ge=1)


class IssuerInput(ContractModel):
    """Who issues the document, printed as a letterhead above the title."""

    name: IssuerText
    address: list[IssuerText] = Field(default_factory=list, max_length=4)
    # Thai tax ID (เลขประจำตัวผู้เสียภาษี); a 13-digit value must pass the check digit.
    tax_id: str | None = Field(default=None, min_length=1, max_length=40)
    # e.g. "สำนักงานใหญ่" or "สาขาที่ 00001", printed after the tax ID.
    branch: str | None = Field(default=None, min_length=1, max_length=100)
    contact: list[IssuerText] = Field(default_factory=list, max_length=3)
    logo: IssuerLogoInput | None = None


class NumberingInput(ContractModel):
    """Ask the job runner for the next running number instead of supplying ``document_id``.

    Numbers look like ``INV-2569-0001`` (yearly, Buddhist year for th-* locales,
    by issue date) or ``INV-0001`` (never reset).
    """

    series: str = Field(min_length=1, max_length=16, pattern=r"^[A-Za-z0-9][A-Za-z0-9-]*$")
    reset: Literal["yearly", "never"] = "yearly"


class CreditNoteInput(ContractModel):
    """The tax invoice a credit note (ใบลดหนี้, §86/10) reduces or a debit note (ใบเพิ่มหนี้, §86/9) raises, and why.

    The line items of a credit-note or debit-note request are the difference.
    """

    original_document_id: str = Field(min_length=1, max_length=40)
    original_issue_date: date
    # Value of the goods or services before VAT on the original tax invoice.
    original_amount: DecimalInput
    reason: str = Field(min_length=1, max_length=300)

    @field_validator("original_amount", mode="before")
    @classmethod
    def parse_amount(cls, value: Any) -> Decimal:
        return Decimal(str(value))


class DiscountInput(ContractModel):
    """A discount on the whole document, before VAT: a fixed ``amount`` or a ``percent`` of the item total (one of the two)."""

    amount: DecimalInput | None = None
    percent: DecimalInput | None = None

    @field_validator("amount", "percent", mode="before")
    @classmethod
    def parse_value(cls, value: Any) -> Decimal | None:
        return None if value is None else Decimal(str(value))


class DepositInput(ContractModel):
    """A deposit already paid (and invoiced) taken off before VAT; ``reference`` is its receipt or tax invoice number."""

    amount: DecimalInput
    reference: str | None = Field(default=None, min_length=1, max_length=40)

    @field_validator("amount", mode="before")
    @classmethod
    def parse_amount(cls, value: Any) -> Decimal:
        return Decimal(str(value))


class SignatureInput(ContractModel):
    """One place to sign at the end of the document: who signs (``label``) and, if known, the printed name."""

    label: str = Field(min_length=1, max_length=60)
    name: str | None = Field(default=None, min_length=1, max_length=100)
    # The engine signs this signer's PDF field with the issuer's certificate (PAdES); one signer at most.
    digital: bool = False

    @model_serializer(mode="wrap")
    def _omit_not_digital(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        # Signers that are not signed by the engine dump as they did before ``digital`` existed.
        data: dict[str, Any] = handler(self)
        if data.get("digital") is False:
            del data["digital"]
        return data


# draft: no number is taken and every page is marked as a draft; issued: the
# normal document; void: a cancelled copy of an issued document.
DocumentStatus = Literal["draft", "issued", "void"]


class DocumentRequest(ContractModel):
    schema_version: str = "document-request.v1"
    template_id: str
    template_version: str
    # Either a caller-supplied number, or ``numbering`` and the job runner assigns one.
    document_id: str | None = None
    numbering: NumberingInput | None = None
    status: DocumentStatus = "issued"
    # Why an issued document is cancelled; required with status "void" only.
    void_reason: str | None = Field(default=None, min_length=1, max_length=300)
    locale: str = "th-TH"
    currency: str
    title: str
    customer_name: str
    issue_date: date
    line_items: list[LineItemInput] = Field(default_factory=list)
    notes: str | None = None
    # Thai withholding tax (ภาษีหัก ณ ที่จ่าย) in percent of the amount before VAT.
    withholding_tax_rate: DecimalInput | None = None
    issuer: IssuerInput | None = None
    # Buyer details printed under the customer line; a §86/4 full tax invoice
    # needs the buyer's address and tax ID (with branch) as well as the seller's.
    customer_address: list[IssuerText] = Field(default_factory=list, max_length=4)
    customer_tax_id: str | None = Field(default=None, min_length=1, max_length=40)
    customer_branch: str | None = Field(default=None, min_length=1, max_length=100)
    # Required for credit-note@1 only.
    credit_note: CreditNoteInput | None = None
    # Required for debit-note@1 only; the same fields.
    debit_note: CreditNoteInput | None = None
    # Taken off the item total before VAT (all items must share one tax rate).
    discount: DiscountInput | None = None
    deposit: DepositInput | None = None
    # Up to three places to sign at the end, side by side.
    signatures: list[SignatureInput] = Field(default_factory=list, max_length=3)

    @field_validator("signatures")
    @classmethod
    def one_digital_signer(cls, value: list[SignatureInput]) -> list[SignatureInput]:
        if sum(signature.digital for signature in value) > 1:
            raise ValueError("only one signer can be signed digitally (the issuer's certificate)")
        return value

    @field_validator("withholding_tax_rate", mode="before")
    @classmethod
    def parse_withholding(cls, value: Any) -> Decimal | None:
        return None if value is None else Decimal(str(value))

    @model_serializer(mode="wrap")
    def _omit_unset_later_fields(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        # Fields added after v1 shipped are left out when unset, so a request
        # dumps (and hashes for idempotency) exactly as it did before them.
        data: dict[str, Any] = handler(self)
        for key in ("document_id", "numbering", "void_reason", "withholding_tax_rate", "issuer", "customer_tax_id", "customer_branch", "credit_note", "debit_note", "discount", "deposit"):
            if key in data and data[key] is None:
                del data[key]
        if data.get("customer_address") == []:
            del data["customer_address"]
        if data.get("signatures") == []:
            del data["signatures"]
        if data.get("status") == "issued":
            del data["status"]
        return data


class DocumentRow(ContractModel):
    cells: list[str]


class DocumentTable(ContractModel):
    headers: list[str]
    rows: list[DocumentRow]


class DocumentImage(ContractModel):
    """A verified local raster image embedded in a section (charts in report@1)."""

    path: str
    media_type: Literal["image/png", "image/jpeg"]
    content_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    caption: str | None = None


class DocumentSection(ContractModel):
    heading: str
    paragraphs: list[str] = Field(default_factory=list)
    tables: list[DocumentTable] = Field(default_factory=list)
    images: list[DocumentImage] = Field(default_factory=list)


class DocumentIssuer(ContractModel):
    """The letterhead as printed: name, ready-labelled lines (address, tax ID, contact) and an optional logo."""

    name: str
    lines: list[str] = Field(default_factory=list)
    logo: DocumentImage | None = None


class DocumentCreditNote(ContractModel):
    """The original tax invoice a credit or debit note refers to, and the reason, as printed."""

    original_document_id: str
    original_issue_date: date
    reason: str


class DocumentSignature(ContractModel):
    """A place to sign as printed: the signer's role and, if given, the name in brackets under the line."""

    label: str
    name: str | None = None
    digital: bool = False

    @model_serializer(mode="wrap")
    def _omit_not_digital(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        data: dict[str, Any] = handler(self)
        if data.get("digital") is False:
            del data["digital"]
        return data


class DocumentIR(ContractModel):
    schema_version: str = "document-ir.v1"
    document_id: str
    template_ref: str
    locale: str
    currency: str
    title: str
    customer_name: str
    issue_date: date
    sections: list[DocumentSection]
    derived_totals: dict[str, str]
    source_refs: list[str] = Field(default_factory=list)
    assumptions: dict[str, str] = Field(default_factory=dict)
    issuer: DocumentIssuer | None = None
    # Ready-labelled buyer lines under the customer line (address, tax ID with branch).
    customer_lines: list[str] = Field(default_factory=list)
    status: DocumentStatus = "issued"
    void_reason: str | None = None
    credit_note: DocumentCreditNote | None = None
    debit_note: DocumentCreditNote | None = None
    # Labels for derived_totals keys that differ from the standard ones (e.g. "ส่วนลด 10%").
    total_labels: dict[str, str] = Field(default_factory=dict)
    signatures: list[DocumentSignature] = Field(default_factory=list)

    @model_serializer(mode="wrap")
    def _omit_unset_parties(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        # Issued documents without an issuer or buyer details dump exactly as they did before those fields existed.
        data: dict[str, Any] = handler(self)
        for key in ("issuer", "void_reason", "credit_note", "debit_note"):
            if key in data and data[key] is None:
                del data[key]
        if data.get("customer_lines") == []:
            del data["customer_lines"]
        if data.get("total_labels") == {}:
            del data["total_labels"]
        if data.get("signatures") == []:
            del data["signatures"]
        if data.get("status") == "issued":
            del data["status"]
        return data


class ArtifactRef(ContractModel):
    filename: str
    media_type: str
    content_hash: str
    byte_size: int
    page_count: int | None = None


class ValidationIssue(ContractModel):
    code: str
    path: str
    message: str


class ScanImportRequest(ContractModel):
    """Versioned request for local, evidence-backed field proposals.

    Exactly one source path must be set. ``source_pdf`` is the original
    PDF-only field and is kept for backward compatibility; ``source_file``
    accepts a PDF, DOCX, or raster image (PNG, JPEG, TIFF, WebP). Both paths
    are relative to the caller's input root.
    """

    schema_version: Literal["scan-import-request.v1"] = "scan-import-request.v1"
    document_id: str = Field(min_length=1, max_length=128)
    source_pdf: str | None = Field(default=None, min_length=1, max_length=512)
    source_file: str | None = Field(default=None, min_length=1, max_length=512)
    locale: str = Field(default="th-TH", min_length=2, max_length=35)

    @model_validator(mode="after")
    def require_exactly_one_source(self) -> ScanImportRequest:
        if (self.source_pdf is None) == (self.source_file is None):
            raise ValueError("set exactly one of source_pdf or source_file")
        return self

    @property
    def source_field(self) -> Literal["source_pdf", "source_file"]:
        """Name of the request field that carries the source path."""

        return "source_pdf" if self.source_pdf is not None else "source_file"

    @property
    def source_path(self) -> str:
        """The relative source path from whichever source field is set."""

        return self.source_pdf if self.source_pdf is not None else (self.source_file or "")


class ScanFieldEvidence(ContractModel):
    page_number: int = Field(ge=1)
    method: Literal["embedded_text", "ocr"]
    source_excerpt: str = Field(min_length=1, max_length=500)


class ScanFieldProposal(ContractModel):
    status: Literal["proposed", "ambiguous"]
    value: Any | None = None
    candidates: list[Any] = Field(default_factory=list)
    evidence: list[ScanFieldEvidence] = Field(default_factory=list)


class ScanPageEvidence(ContractModel):
    page_number: int = Field(ge=1)
    method: Literal["embedded_text", "ocr", "none"]
    character_count: int = Field(ge=0)
    issue_code: str | None = None


class ScanImportIssue(ContractModel):
    code: str
    path: str
    message: str


class ScanImportManifest(ContractModel):
    schema_version: Literal["scan-import-manifest.v1"] = "scan-import-manifest.v1"
    source_sha256: str
    source_byte_size: int = Field(ge=0)
    page_count: int = Field(ge=0)
    ocr_pages_used: int = Field(ge=0)
    local_compute_cost: Literal["unknown"] = "unknown"
    engine: str = "documents-scan-import.v1"


class ScanImportQA(ContractModel):
    field_provenance_complete: bool
    required_fields_complete: bool
    no_ambiguous_fields: bool
    accepted: bool


class ScanImportResult(ContractModel):
    schema_version: Literal["scan-import-result.v1"] = "scan-import-result.v1"
    document_id: str
    status: Literal["complete", "needs_input", "rejected"]
    fields: dict[str, ScanFieldProposal] = Field(default_factory=dict)
    missing_required: list[str] = Field(default_factory=list)
    ambiguous_fields: list[str] = Field(default_factory=list)
    issues: list[ScanImportIssue] = Field(default_factory=list)
    page_evidence: list[ScanPageEvidence] = Field(default_factory=list)
    manifest: ScanImportManifest | None = None
    model_calls: Literal[0] = 0
    qa: ScanImportQA
