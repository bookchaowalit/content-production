"""PAdES signing of a rendered PDF with the issuer's certificate (a PKCS#12 file named in the environment).

The certificate and its passphrase never come from a request: an operator sets

- ``DOCUMENT_PRODUCTION_SIGNING_P12``: path to the ``.p12``/``.pfx`` file (key and certificate);
- ``DOCUMENT_PRODUCTION_SIGNING_PASSWORD_FILE``: path to a file holding its passphrase (optional);
- ``DOCUMENT_PRODUCTION_SIGNING_CHAIN``: path to a PEM file with intermediate certificates (optional);
- ``DOCUMENT_PRODUCTION_SIGNING_TSA_URL``: an RFC 3161 time-stamp server, for PAdES B-T (optional; B-B without it).
"""

from __future__ import annotations

import os
from io import BytesIO
from pathlib import Path

from pyhanko.pdf_utils.font.opentype import GlyphAccumulatorFactory
from pyhanko.pdf_utils.incremental_writer import IncrementalPdfFileWriter
from pyhanko.pdf_utils.reader import PdfFileReader
from pyhanko.pdf_utils.text import TextBoxStyle
from pyhanko.sign import fields, signers, timestamps
from pyhanko.sign.validation import SignatureCoverageLevel, validate_pdf_signature
from pyhanko.sign.validation.errors import SignatureValidationError
from pyhanko.stamp import TextStampStyle
from pyhanko_certvalidator import ValidationContext

P12_ENV = "DOCUMENT_PRODUCTION_SIGNING_P12"
PASSWORD_FILE_ENV = "DOCUMENT_PRODUCTION_SIGNING_PASSWORD_FILE"
CHAIN_ENV = "DOCUMENT_PRODUCTION_SIGNING_CHAIN"
TSA_ENV = "DOCUMENT_PRODUCTION_SIGNING_TSA_URL"


class SigningError(RuntimeError):
    """Signing was asked for but the certificate is not set up or cannot be used. Never carries the passphrase."""


def _signer() -> signers.SimpleSigner:
    p12 = os.environ.get(P12_ENV)
    if not p12:
        raise SigningError(f"a digital signature was requested but {P12_ENV} is not set")
    if not Path(p12).is_file():
        raise SigningError(f"{P12_ENV} {p12} does not exist")
    passphrase = None
    password_file = os.environ.get(PASSWORD_FILE_ENV)
    if password_file:
        try:
            passphrase = Path(password_file).read_bytes().rstrip(b"\r\n")
        except OSError as exc:
            raise SigningError(f"{PASSWORD_FILE_ENV} cannot be read") from exc
    chain = os.environ.get(CHAIN_ENV)
    signer = signers.SimpleSigner.load_pkcs12(p12, ca_chain_files=[chain] if chain else None, passphrase=passphrase)
    if signer is None:
        raise SigningError(f"the certificate in {P12_ENV} could not be opened (wrong passphrase or not a PKCS#12 file)")
    return signer


def sign_pdf(source: Path, target: Path, field_name: str, *, reason: str, thai: bool, font_path: str | None) -> None:
    """Sign the empty field ``field_name`` of ``source`` (PAdES, SHA-256) and write the result to ``target``."""

    signer = _signer()
    stamp_text = ("ลงนามดิจิทัลโดย" if thai else "Digitally signed by") + " %(signer)s\n%(ts)s"
    box = TextBoxStyle(font=GlyphAccumulatorFactory(font_path), font_size=7) if font_path else TextBoxStyle(font_size=7)
    style = TextStampStyle(stamp_text=stamp_text, text_box_style=box, timestamp_format="%Y-%m-%d %H:%M %Z", border_width=0)
    tsa = os.environ.get(TSA_ENV)
    meta = signers.PdfSignatureMetadata(field_name=field_name, subfilter=fields.SigSeedSubFilter.PADES, md_algorithm="sha256", reason=reason)
    pdf_signer = signers.PdfSigner(meta, signer=signer, stamp_style=style, timestamper=timestamps.HTTPTimeStamper(tsa) if tsa else None)
    with source.open("rb") as handle:
        writer = IncrementalPdfFileWriter(handle)
        output = pdf_signer.sign_pdf(writer, existing_fields_only=True, output=BytesIO())
    target.write_bytes(output.getvalue())


def check_signature(path: Path, field_name: str) -> str | None:
    """``None`` when ``field_name`` holds an intact, valid signature over the whole file; otherwise what is wrong.

    Trust in the certificate is the reader's call (Acrobat, the buyer's own list), so the signer's own
    certificate is taken as the trust root here: this checks the bytes, not who issued the certificate.
    """

    with path.open("rb") as handle:
        reader = PdfFileReader(handle)
        signature = next((item for item in reader.embedded_signatures if item.field_name == field_name), None)
        if signature is None:
            return "not signed"
        try:
            status = validate_pdf_signature(signature, ValidationContext(trust_roots=[signature.signer_cert]))
        except (SignatureValidationError, ValueError) as exc:
            return f"cannot be checked: {exc}"
        if not (status.intact and status.valid):
            return "signature does not match the file"
        if status.coverage != SignatureCoverageLevel.ENTIRE_FILE:
            return "file changed after signing"
        return None
