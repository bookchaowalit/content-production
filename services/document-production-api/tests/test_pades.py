"""PAdES signing of one PDF signature field with the issuer's certificate (a throwaway test certificate here)."""

import datetime

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import pkcs12
from cryptography.x509.oid import NameOID
from document_ir import DocumentRequest
from document_production import RenderError, jobs
from document_production.manual import build_word_guide
from document_production.pdf_signing import P12_ENV, PASSWORD_FILE_ENV, check_signature
from document_production.qa import qa_document
from document_production.recipe import build_document_ir
from document_production.renderers import render_document
from pydantic import ValidationError
from pyhanko.pdf_utils.reader import PdfFileReader
from test_recipe import sample_request

SIGNERS = [{"label": "ผู้รับเงิน", "name": "นายสมชาย ใจดี"}, {"label": "ผู้มีอำนาจลงนาม", "digital": True}]
TEST_PASSPHRASE = b"test-only-passphrase"


@pytest.fixture
def certificate(tmp_path, monkeypatch):
    """A self-signed test certificate in a PKCS#12 file, with its passphrase in a file, set in the environment."""

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "บริษัท ทดสอบ จำกัด"), x509.NameAttribute(NameOID.COUNTRY_NAME, "TH")])
    now = datetime.datetime.now(datetime.UTC)
    cert = (
        x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
        .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=30))
        .add_extension(x509.KeyUsage(True, True, False, False, False, False, False, False, False), critical=True)
        .sign(key, hashes.SHA256())
    )
    p12 = tmp_path / "issuer.p12"
    p12.write_bytes(pkcs12.serialize_key_and_certificates(b"issuer", key, cert, None, serialization.BestAvailableEncryption(TEST_PASSPHRASE)))
    password = tmp_path / "issuer.pass"
    password.write_bytes(TEST_PASSPHRASE + b"\n")
    monkeypatch.setenv(P12_ENV, str(p12))
    monkeypatch.setenv(PASSWORD_FILE_ENV, str(password))
    return p12


def signed_fields(pdf) -> list[str]:
    with pdf.open("rb") as handle:
        return [signature.field_name for signature in PdfFileReader(handle).embedded_signatures]


def test_digital_is_optional_and_one_signer_at_most():
    plain = DocumentRequest.model_validate(sample_request(signatures=[{"label": "a"}]))
    assert plain.model_dump(mode="json")["signatures"] == [{"label": "a", "name": None}]
    marked = DocumentRequest.model_validate(sample_request(signatures=SIGNERS))
    assert marked.model_dump(mode="json")["signatures"][1]["digital"] is True
    with pytest.raises(ValidationError, match="only one signer"):
        DocumentRequest.model_validate(sample_request(signatures=[{"label": "a", "digital": True}, {"label": "b", "digital": True}]))
    ir = build_document_ir(sample_request(signatures=SIGNERS))
    assert [signature.digital for signature in ir.signatures] == [False, True]
    assert "digital" not in ir.model_dump(mode="json")["signatures"][0]


def test_thai_invoice_signed_with_the_issuer_certificate(tmp_path, certificate):
    result = jobs.run_invoice_job(sample_request(locale="th-TH", title="ใบแจ้งหนี้", signatures=SIGNERS), tmp_path / "job", "pades")
    assert result.status == "accepted", result.qa
    pdf = result.manifest_path.parent / "document.pdf"
    assert signed_fields(pdf) == ["signature_2"]  # signature_1 stays empty for the customer
    assert check_signature(pdf, "signature_2") is None
    with pdf.open("rb") as handle:
        signature = PdfFileReader(handle).embedded_signatures[0]
        assert signature.sig_object["/SubFilter"] == "/ETSI.CAdES.detached"
        assert signature.sig_object["/Reason"] == "ผู้มีอำนาจลงนาม"
        assert "บริษัท ทดสอบ จำกัด" in signature.signer_cert.subject.human_friendly


def test_signing_needs_a_certificate(tmp_path, monkeypatch):
    monkeypatch.delenv(P12_ENV, raising=False)
    with pytest.raises(RenderError, match=P12_ENV):
        render_document(build_document_ir(sample_request(signatures=SIGNERS)), tmp_path)
    assert not list(tmp_path.glob("document.pdf*"))


def test_wrong_passphrase_is_reported_without_the_passphrase(tmp_path, certificate, monkeypatch):
    wrong = tmp_path / "wrong.pass"
    wrong.write_text("not-the-passphrase")
    monkeypatch.setenv(PASSWORD_FILE_ENV, str(wrong))
    with pytest.raises(RenderError, match="could not be opened") as caught:
        render_document(build_document_ir(sample_request(signatures=SIGNERS)), tmp_path / "out")
    assert "not-the-passphrase" not in str(caught.value) and TEST_PASSPHRASE.decode() not in str(caught.value)


def test_qa_catches_a_changed_or_unsigned_pdf(tmp_path, certificate):
    ir = build_document_ir(sample_request(signatures=SIGNERS))
    artifacts = render_document(ir, tmp_path)
    assert qa_document(ir, artifacts, tmp_path).issues == []
    pdf = tmp_path / "document.pdf"
    data = pdf.read_bytes()
    at = data.index(b"ReportLab")
    pdf.write_bytes(data[:at] + b"ReportLaX" + data[at + 9 :])  # same length, inside the signed bytes
    assert check_signature(pdf, "signature_2") is not None
    ir.signatures[0] = ir.signatures[0].model_copy(update={"digital": True})
    found = [issue["message"] for issue in qa_document(ir, artifacts, tmp_path).issues if issue["code"] == "pdf_signature_invalid"]
    assert any("signature_1 not signed" in message for message in found)
    assert any("signature_2" in message for message in found)


def test_word_guide_says_where_to_sign_the_pdf():
    ir = build_document_ir(sample_request(locale="th-TH", signatures=SIGNERS))
    steps = [step for step in build_word_guide(ir).steps if step.tool.startswith("Acrobat")]
    assert len(steps) == 1 and steps[0].value == "ช่อง signature_2" and steps[0].target == "ผู้มีอำนาจลงนาม"
