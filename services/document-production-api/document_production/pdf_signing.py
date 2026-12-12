"""PAdES signing of a rendered PDF with the issuer's certificate (a PKCS#12 file named in the environment).

The certificate and its passphrase never come from a request: an operator sets

- ``DOCUMENT_PRODUCTION_SIGNING_P12``: path to the ``.p12``/``.pfx`` file (key and certificate);
- ``DOCUMENT_PRODUCTION_SIGNING_PASSWORD_FILE``: path to a file holding its passphrase (optional);
- ``DOCUMENT_PRODUCTION_SIGNING_CHAIN``: path to a PEM file with intermediate certificates (optional);
- ``DOCUMENT_PRODUCTION_SIGNING_TSA_URL``: an RFC 3161 time-stamp server (needed from B-T up);
- ``DOCUMENT_PRODUCTION_SIGNING_LEVEL``: ``B-B``, ``B-T``, ``B-LT`` or ``B-LTA`` (default: B-T with a
  time-stamp server, B-B without);
- ``DOCUMENT_PRODUCTION_SIGNING_TRUST_ROOTS``: PEM file with the root certificates of the signer's and the
  time-stamp server's CAs (needed for B-LT and B-LTA, which fetch OCSP/CRL data when signing).

A B-LTA file stays checkable only while the certificate of its last archive time-stamp is valid. Before that
certificate expires, :func:`renew_archive_timestamp` adds fresh OCSP/CRL data for it and a new archive
time-stamp over the whole file (same TSA and trust-root settings; the signing key is not needed).
"""

from __future__ import annotations

import datetime
import os
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path

from pyhanko.keys import load_certs_from_pemder
from pyhanko.pdf_utils.font.opentype import GlyphAccumulatorFactory
from pyhanko.pdf_utils.incremental_writer import IncrementalPdfFileWriter
from pyhanko.pdf_utils.reader import PdfFileReader
from pyhanko.pdf_utils.text import TextBoxStyle
from pyhanko.sign import fields, signers, timestamps
from pyhanko.sign.diff_analysis import ModificationLevel
from pyhanko.sign.signers.pdf_signer import PdfTimeStamper
from pyhanko.sign.validation import (
    DocumentSecurityStore,
    SignatureCoverageLevel,
    validate_pdf_signature,
    validate_pdf_timestamp,
)
from pyhanko.sign.validation.errors import SignatureValidationError
from pyhanko.stamp import TextStampStyle
from pyhanko_certvalidator import ValidationContext

P12_ENV = "DOCUMENT_PRODUCTION_SIGNING_P12"
PASSWORD_FILE_ENV = "DOCUMENT_PRODUCTION_SIGNING_PASSWORD_FILE"
CHAIN_ENV = "DOCUMENT_PRODUCTION_SIGNING_CHAIN"
TSA_ENV = "DOCUMENT_PRODUCTION_SIGNING_TSA_URL"
LEVEL_ENV = "DOCUMENT_PRODUCTION_SIGNING_LEVEL"
TRUST_ROOTS_ENV = "DOCUMENT_PRODUCTION_SIGNING_TRUST_ROOTS"
LEVELS = ("B-B", "B-T", "B-LT", "B-LTA")
# Name of the document time-stamp field B-LTA adds after the signature.
ARCHIVE_TIMESTAMP_FIELD = "archive_timestamp"


class SigningError(RuntimeError):
    """Signing was asked for but the certificate is not set up or cannot be used. Never carries the passphrase."""


def signing_level() -> str:
    """The PAdES baseline level set for this server."""

    level = os.environ.get(LEVEL_ENV) or ("B-T" if os.environ.get(TSA_ENV) else "B-B")
    if level not in LEVELS:
        raise SigningError(f"{LEVEL_ENV} must be one of {', '.join(LEVELS)}, not {level!r}")
    return level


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


def _timestamper(level: str) -> timestamps.TimeStamper | None:
    tsa = os.environ.get(TSA_ENV)
    if level == "B-B":
        return timestamps.HTTPTimeStamper(tsa) if tsa else None
    if not tsa:
        raise SigningError(f"PAdES {level} needs a time-stamp server: set {TSA_ENV}")
    return timestamps.HTTPTimeStamper(tsa)


def _validation_context(level: str) -> ValidationContext | None:
    """For B-LT and up: the roots to validate the signer and the time-stamp server against, fetching OCSP/CRL data."""

    if level not in ("B-LT", "B-LTA"):
        return None
    roots = os.environ.get(TRUST_ROOTS_ENV)
    if not roots or not Path(roots).is_file():
        raise SigningError(f"PAdES {level} needs the CA root certificates: set {TRUST_ROOTS_ENV} to a PEM file")
    try:
        trust_roots = list(load_certs_from_pemder([roots]))
    except (OSError, ValueError) as exc:
        raise SigningError(f"{TRUST_ROOTS_ENV} cannot be read as PEM/DER certificates") from exc
    return ValidationContext(trust_roots=trust_roots, allow_fetching=True)


def sign_pdf(source: Path, target: Path, field_name: str, *, reason: str, thai: bool, font_path: str | None) -> None:
    """Sign the empty field ``field_name`` of ``source`` (PAdES, SHA-256, at :func:`signing_level`) into ``target``."""

    level = signing_level()
    # Settings first (cheap, clear errors), then the certificate.
    context = _validation_context(level)
    timestamper = _timestamper(level)
    signer = _signer()
    stamp_text = ("ลงนามดิจิทัลโดย" if thai else "Digitally signed by") + " %(signer)s\n%(ts)s"
    box = TextBoxStyle(font=GlyphAccumulatorFactory(font_path), font_size=7) if font_path else TextBoxStyle(font_size=7)
    style = TextStampStyle(stamp_text=stamp_text, text_box_style=box, timestamp_format="%Y-%m-%d %H:%M %Z", border_width=0)
    meta = signers.PdfSignatureMetadata(
        field_name=field_name,
        subfilter=fields.SigSeedSubFilter.PADES,
        md_algorithm="sha256",
        reason=reason,
        embed_validation_info=context is not None,
        use_pades_lta=level == "B-LTA",
        timestamp_field_name=ARCHIVE_TIMESTAMP_FIELD if level == "B-LTA" else None,
        validation_context=context,
    )
    pdf_signer = signers.PdfSigner(meta, signer=signer, stamp_style=style, timestamper=timestamper)
    try:
        with source.open("rb") as handle:
            writer = IncrementalPdfFileWriter(handle)
            output = pdf_signer.sign_pdf(writer, existing_fields_only=True, output=BytesIO())
    except SigningError:
        raise
    except Exception as exc:  # a TSA or OCSP/CRL server that cannot be reached, a certificate that does not validate
        raise SigningError(f"PAdES {level} signing did not complete: {type(exc).__name__}: {exc}") from exc
    target.write_bytes(output.getvalue())


def check_signature(path: Path, field_name: str, level: str | None = None) -> str | None:
    """``None`` when ``field_name`` holds an intact, valid signature at ``level``; otherwise what is wrong.

    Trust in the certificate is the reader's call (Acrobat, the buyer's own list), so the signer's own
    certificate is taken as the trust root here: this checks the bytes and what the level adds (a signature
    time-stamp from B-T, OCSP/CRL data in the document security store from B-LT, an archive time-stamp
    for B-LTA), not who issued the certificate.
    """

    level = level or signing_level()
    with path.open("rb") as handle:
        reader = PdfFileReader(handle)
        signature = next((item for item in reader.embedded_regular_signatures if item.field_name == field_name), None)
        if signature is None:
            return "not signed"
        try:
            status = validate_pdf_signature(signature, ValidationContext(trust_roots=[signature.signer_cert]))
        except (SignatureValidationError, ValueError) as exc:
            return f"cannot be checked: {exc}"
        if not (status.intact and status.valid):
            return "signature does not match the file"
        # B-LT and B-LTA add the DSS (and an archive time-stamp) after the signature; nothing else may follow it.
        allowed = (ModificationLevel.NONE, ModificationLevel.LTA_UPDATES) if level in ("B-LT", "B-LTA") else (ModificationLevel.NONE,)
        if status.coverage != SignatureCoverageLevel.ENTIRE_FILE and status.modification_level not in allowed:
            return "file changed after signing"
        if level != "B-B" and status.timestamp_validity is None:
            return f"no signature time-stamp ({level})"
        if level in ("B-LT", "B-LTA"):
            store = DocumentSecurityStore.read_dss(reader) if "/DSS" in reader.root else None
            if store is None or not (store.crls or store.ocsps):
                return f"no OCSP/CRL data in the document security store ({level})"
        if level == "B-LTA":
            archive = [item for item in reader.embedded_timestamp_signatures if item.signed_revision > signature.signed_revision]
            if not archive:
                return "no archive time-stamp (B-LTA)"
            try:
                stamp = validate_pdf_timestamp(archive[-1], ValidationContext(trust_roots=[archive[-1].signer_cert]))
            except (SignatureValidationError, ValueError) as exc:
                return f"archive time-stamp cannot be checked: {exc}"
            if not (stamp.intact and stamp.valid):
                return "archive time-stamp does not match the file"
            # Only more OCSP/CRL data (for the time-stamp server) may follow the archive time-stamp.
            if stamp.coverage != SignatureCoverageLevel.ENTIRE_FILE and stamp.modification_level not in allowed:
                return "file changed after the archive time-stamp"
        return None


@dataclass(frozen=True)
class Renewal:
    """What :func:`renew_archive_timestamp` did."""

    field_name: str
    expired_before: datetime.datetime
    expires_now: datetime.datetime


def archive_timestamp_expiry(path: Path) -> datetime.datetime | None:
    """When the certificate of the last archive time-stamp in ``path`` expires; ``None`` without one."""

    with path.open("rb") as handle:
        reader = PdfFileReader(handle)
        stamps = reader.embedded_timestamp_signatures
        if not stamps:
            return None
        return stamps[-1].signer_cert.not_valid_after


def signature_names(path: Path) -> list[str]:
    """Field names of the signatures (not the time-stamps) in ``path``."""

    with path.open("rb") as handle:
        return [item.field_name for item in PdfFileReader(handle).embedded_regular_signatures]


def _next_field_name(reader: PdfFileReader) -> str:
    taken = {item.field_name for item in reader.embedded_signatures}
    number = 2
    while f"{ARCHIVE_TIMESTAMP_FIELD}_{number}" in taken:
        number += 1
    return f"{ARCHIVE_TIMESTAMP_FIELD}_{number}"


def renew_archive_timestamp(source: Path, target: Path) -> Renewal:
    """Write ``source`` plus OCSP/CRL data for its last archive time-stamp and a new archive time-stamp to ``target``.

    ``source`` must already be B-LTA, and every signature in it must check out at B-LTA (:func:`check_signature`)
    with an unexpired last time-stamp, so a changed or lapsed file is never extended. ``source`` is not changed.
    """

    if source.resolve() == target.resolve():
        raise SigningError("write the renewed file to a new path; the original is kept as it is")
    context = _validation_context("B-LTA")
    timestamper = _timestamper("B-LTA")
    # pyHanko does not refuse a file whose last time-stamp no longer matches, so check everything first.
    try:
        names = signature_names(source)
        problems = [f"{name}: {problem}" for name in names if (problem := check_signature(source, name, "B-LTA"))]
    except (OSError, ValueError) as exc:
        raise SigningError(f"{source.name} cannot be read as a signed PDF ({type(exc).__name__})") from exc
    if not names:
        raise SigningError(f"{source.name} has no signature")
    if problems:
        raise SigningError(f"{source.name} does not check out, so it is not renewed: {'; '.join(problems)}")
    with source.open("rb") as handle:
        reader = PdfFileReader(handle)
        stamps = reader.embedded_timestamp_signatures
        if not stamps:
            raise SigningError(f"{source.name} has no archive time-stamp to renew (sign it at B-LTA first)")
        expired_before = stamps[-1].signer_cert.not_valid_after
        if expired_before <= datetime.datetime.now(datetime.UTC):
            raise SigningError(
                f"the last archive time-stamp of {source.name} expired on {expired_before:%Y-%m-%d}; it can no longer be renewed"
            )
        field_name = _next_field_name(reader)
        stamper = PdfTimeStamper(timestamper, field_name=field_name)
        try:
            output = stamper.update_archival_timestamp_chain(reader, context, in_place=False, output=BytesIO())
        except SigningError:
            raise
        except Exception as exc:  # a TSA or OCSP/CRL server that cannot be reached, a chain that does not validate
            raise SigningError(f"archive time-stamp renewal did not complete: {type(exc).__name__}: {exc}") from exc
    target.write_bytes(output.getvalue())
    expires_now = archive_timestamp_expiry(target)
    assert expires_now is not None
    return Renewal(field_name=field_name, expired_before=expired_before, expires_now=expires_now)
