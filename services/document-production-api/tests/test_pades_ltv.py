"""PAdES B-T, B-LT and B-LTA, offline: a throwaway test CA, its CRL and a dummy time-stamp server."""

import datetime

import pytest
from asn1crypto import crl as asn1_crl
from asn1crypto import keys as asn1_keys
from asn1crypto import x509 as asn1_x509
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import pkcs12
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
from document_production import RenderError, jobs, pdf_signing
from document_production.pdf_signing import (
    ARCHIVE_TIMESTAMP_FIELD,
    LEVEL_ENV,
    P12_ENV,
    PASSWORD_FILE_ENV,
    TRUST_ROOTS_ENV,
    TSA_ENV,
    SigningError,
    check_signature,
    signing_level,
)
from document_production.recipe import build_document_ir
from document_production.renderers import render_document
from pyhanko.pdf_utils.reader import PdfFileReader
from pyhanko.sign import timestamps
from pyhanko.sign.validation import DocumentSecurityStore
from pyhanko_certvalidator import ValidationContext
from test_recipe import sample_request

SIGNERS = [{"label": "ผู้รับเงิน"}, {"label": "ผู้มีอำนาจลงนาม", "name": "นางสาวสมศรี มีสุข", "digital": True}]
NOW = datetime.datetime.now(datetime.UTC)
TEST_PASSPHRASE = b"test-only-passphrase"


def _name(common_name: str) -> x509.Name:
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, common_name), x509.NameAttribute(NameOID.COUNTRY_NAME, "TH")])


def _issue(subject: str, issuer: x509.Certificate | None, issuer_key, key, *, ca: bool = False, timestamping: bool = False) -> x509.Certificate:
    builder = (
        x509.CertificateBuilder().subject_name(_name(subject)).issuer_name(issuer.subject if issuer else _name(subject))
        .public_key(key.public_key()).serial_number(x509.random_serial_number())
        .not_valid_before(NOW - datetime.timedelta(days=1)).not_valid_after(NOW + datetime.timedelta(days=365))
        .add_extension(x509.BasicConstraints(ca=ca, path_length=None), critical=True)
    )
    if ca:
        builder = builder.add_extension(x509.KeyUsage(False, False, False, False, False, True, True, False, False), critical=True)
    else:
        builder = builder.add_extension(x509.KeyUsage(True, True, False, False, False, False, False, False, False), critical=True)
        point = x509.DistributionPoint([x509.UniformResourceIdentifier("http://ca.test.invalid/root.crl")], None, None, None)
        builder = builder.add_extension(x509.CRLDistributionPoints([point]), critical=False)
    if timestamping:
        builder = builder.add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.TIME_STAMPING]), critical=True)
    return builder.sign(issuer_key, hashes.SHA256())


def _der(cert: x509.Certificate) -> bytes:
    return cert.public_bytes(serialization.Encoding.DER)


@pytest.fixture
def test_ca(tmp_path, monkeypatch):
    """A test root CA that issued the signer's certificate (PKCS#12 in the environment) and a TSA certificate.

    The time-stamp server and the OCSP/CRL fetching are replaced by a dummy TSA and the CA's CRL handed over
    directly, so nothing goes on the network.
    """

    root_key, signer_key, tsa_key = (rsa.generate_private_key(public_exponent=65537, key_size=2048) for _ in range(3))
    root = _issue("Test Root CA", None, root_key, root_key, ca=True)
    signer = _issue("บริษัท ทดสอบ จำกัด", root, root_key, signer_key)
    tsa = _issue("Test TSA", root, root_key, tsa_key, timestamping=True)
    crl = (
        x509.CertificateRevocationListBuilder().issuer_name(root.subject).last_update(NOW - datetime.timedelta(hours=1))
        .next_update(NOW + datetime.timedelta(days=7)).sign(root_key, hashes.SHA256())
    )
    p12 = tmp_path / "issuer.p12"
    p12.write_bytes(pkcs12.serialize_key_and_certificates(b"issuer", signer_key, signer, [root], serialization.BestAvailableEncryption(TEST_PASSPHRASE)))
    password = tmp_path / "issuer.pass"
    password.write_bytes(TEST_PASSPHRASE)
    roots = tmp_path / "roots.pem"
    roots.write_bytes(root.public_bytes(serialization.Encoding.PEM))
    monkeypatch.setenv(P12_ENV, str(p12))
    monkeypatch.setenv(PASSWORD_FILE_ENV, str(password))
    monkeypatch.setenv(TSA_ENV, "http://tsa.test.invalid")
    monkeypatch.setenv(TRUST_ROOTS_ENV, str(roots))

    tsa_key_info = asn1_keys.PrivateKeyInfo.load(tsa_key.private_bytes(serialization.Encoding.DER, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    dummy_tsa = timestamps.DummyTimeStamper(tsa_cert=asn1_x509.Certificate.load(_der(tsa)), tsa_key=tsa_key_info, certs_to_embed=None)
    monkeypatch.setattr(pdf_signing, "_timestamper", lambda level: dummy_tsa if level != "B-B" else None)
    crls = [asn1_crl.CertificateList.load(crl.public_bytes(serialization.Encoding.DER))]

    def offline_context(level):
        if level not in ("B-LT", "B-LTA"):
            return None
        return ValidationContext(trust_roots=[asn1_x509.Certificate.load(_der(root))], crls=crls, allow_fetching=False)

    monkeypatch.setattr(pdf_signing, "_validation_context", offline_context)
    return root


def _signed(tmp_path, level: str, monkeypatch):
    monkeypatch.setenv(LEVEL_ENV, level)
    result = jobs.run_invoice_job(sample_request(locale="th-TH", title="ใบแจ้งหนี้", signatures=SIGNERS), tmp_path / level, level)
    assert result.status == "accepted", result.qa["issues"]
    return result.manifest_path.parent / "document.pdf"


def test_level_defaults_and_rejects_unknown_values(monkeypatch):
    monkeypatch.delenv(LEVEL_ENV, raising=False)
    monkeypatch.delenv(TSA_ENV, raising=False)
    assert signing_level() == "B-B"
    monkeypatch.setenv(TSA_ENV, "http://tsa.example")
    assert signing_level() == "B-T"
    monkeypatch.setenv(LEVEL_ENV, "B-LTV")
    with pytest.raises(SigningError, match="B-B, B-T, B-LT, B-LTA"):
        signing_level()


def test_b_t_has_a_signature_time_stamp(tmp_path, test_ca, monkeypatch):
    pdf = _signed(tmp_path, "B-T", monkeypatch)
    with pdf.open("rb") as handle:
        reader = PdfFileReader(handle)
        assert [item.field_name for item in reader.embedded_regular_signatures] == ["signature_2"]
        assert "/DSS" not in reader.root and reader.embedded_timestamp_signatures == []
    assert check_signature(pdf, "signature_2", "B-T") is None
    assert check_signature(pdf, "signature_2", "B-LT") == "no OCSP/CRL data in the document security store (B-LT)"


def test_b_lt_stores_certificates_and_crl(tmp_path, test_ca, monkeypatch):
    pdf = _signed(tmp_path, "B-LT", monkeypatch)
    with pdf.open("rb") as handle:
        reader = PdfFileReader(handle)
        store = DocumentSecurityStore.read_dss(reader)
        assert len(store.crls) == 1 and len(list(store.certs)) >= 2
        assert reader.embedded_timestamp_signatures == []
    assert check_signature(pdf, "signature_2", "B-LT") is None
    assert check_signature(pdf, "signature_2", "B-LTA") == "no archive time-stamp (B-LTA)"


def test_b_lta_adds_an_archive_time_stamp(tmp_path, test_ca, monkeypatch):
    pdf = _signed(tmp_path, "B-LTA", monkeypatch)
    with pdf.open("rb") as handle:
        reader = PdfFileReader(handle)
        assert [item.field_name for item in reader.embedded_timestamp_signatures] == [ARCHIVE_TIMESTAMP_FIELD]
        assert DocumentSecurityStore.read_dss(reader).crls
    assert check_signature(pdf, "signature_2", "B-LTA") is None
    data = pdf.read_bytes()
    at = data.index(b"ReportLab")
    pdf.write_bytes(data[:at] + b"ReportLaX" + data[at + 9 :])
    assert check_signature(pdf, "signature_2", "B-LTA") == "signature does not match the file"


def test_b_lt_without_revocation_data_is_not_accepted(tmp_path, test_ca, monkeypatch):
    # The CA's CRL cannot be had (a revocation server that does not answer): QA must not pass a B-LT file without it.
    roots = [test_ca]
    monkeypatch.setattr(
        pdf_signing,
        "_validation_context",
        lambda level: ValidationContext(trust_roots=[asn1_x509.Certificate.load(_der(roots[0]))], allow_fetching=False),
    )
    monkeypatch.setenv(LEVEL_ENV, "B-LT")
    try:
        result = jobs.run_invoice_job(sample_request(signatures=SIGNERS), tmp_path / "job", "norev")
    except RenderError as exc:
        assert "B-LT" in str(exc)
    else:
        assert result.status != "accepted"
        assert "no OCSP/CRL data" in str(result.qa)


def test_higher_levels_need_a_time_stamp_server_and_roots(tmp_path, monkeypatch):
    certificate = tmp_path / "missing.p12"
    certificate.write_bytes(b"")
    monkeypatch.setenv(P12_ENV, str(certificate))
    monkeypatch.delenv(TSA_ENV, raising=False)
    monkeypatch.delenv(TRUST_ROOTS_ENV, raising=False)
    ir = build_document_ir(sample_request(signatures=SIGNERS))
    monkeypatch.setenv(LEVEL_ENV, "B-LTA")
    with pytest.raises(RenderError, match=TRUST_ROOTS_ENV):
        render_document(ir, tmp_path / "a")
    monkeypatch.setenv(TRUST_ROOTS_ENV, str(certificate))
    monkeypatch.setenv(LEVEL_ENV, "B-T")
    with pytest.raises(RenderError, match=TSA_ENV):
        render_document(ir, tmp_path / "b")


def test_word_guide_says_how_to_add_verification_data():
    from document_production.manual import build_word_guide

    steps = [step for step in build_word_guide(build_document_ir(sample_request(signatures=SIGNERS))).steps if "Add Verification Information" in step.tool]
    assert len(steps) == 1 and steps[0].target == "ผู้มีอำนาจลงนาม"


def test_renewal_adds_a_new_archive_time_stamp(tmp_path, test_ca, monkeypatch):
    from document_production import cli
    from document_production.pdf_signing import (
        archive_timestamp_expiry,
        renew_archive_timestamp,
    )

    pdf = _signed(tmp_path, "B-LTA", monkeypatch)
    original = pdf.read_bytes()
    renewed = tmp_path / "renewed.pdf"
    renewal = renew_archive_timestamp(pdf, renewed)
    assert renewal.field_name == f"{ARCHIVE_TIMESTAMP_FIELD}_2"
    assert pdf.read_bytes() == original and renewed.read_bytes().startswith(original)
    with renewed.open("rb") as handle:
        reader = PdfFileReader(handle)
        assert [item.field_name for item in reader.embedded_timestamp_signatures] == [ARCHIVE_TIMESTAMP_FIELD, renewal.field_name]
    assert check_signature(renewed, "signature_2", "B-LTA") is None
    assert archive_timestamp_expiry(renewed) == renewal.expires_now

    # A second renewal goes on the end of the chain.
    again = tmp_path / "again.pdf"
    assert renew_archive_timestamp(renewed, again).field_name == f"{ARCHIVE_TIMESTAMP_FIELD}_3"
    assert check_signature(again, "signature_2", "B-LTA") is None

    # The CLI renews only when it is due, and checks the signatures afterwards.
    later = tmp_path / "later.pdf"
    assert cli.main(["renew-timestamp", "--input", str(again), "--output", str(later), "--if-expires-within", "30"]) == 0
    assert not later.exists()
    assert cli.main(["renew-timestamp", "--input", str(again), "--output", str(later), "--if-expires-within", "400"]) == 0
    assert check_signature(later, "signature_2", "B-LTA") is None


def test_renewal_refuses_files_it_cannot_extend(tmp_path, test_ca, monkeypatch):
    from document_production import cli
    from document_production.pdf_signing import renew_archive_timestamp

    b_lt = _signed(tmp_path, "B-LT", monkeypatch)
    with pytest.raises(SigningError, match="no archive time-stamp"):
        renew_archive_timestamp(b_lt, tmp_path / "out.pdf")
    assert cli.main(["renew-timestamp", "--input", str(b_lt), "--output", str(tmp_path / "out.pdf")]) == 2
    b_lta = _signed(tmp_path, "B-LTA", monkeypatch)
    with pytest.raises(SigningError, match="new path"):
        renew_archive_timestamp(b_lta, b_lta)
    # A file changed after its archive time-stamp does not validate, so it is not renewed.
    # (one byte of the zero padding after the signature, which only the archive time-stamp covers)
    data = bytearray(b_lta.read_bytes())
    start = data.index(b"/Contents <")
    index = data.index(b">", start) - 1
    assert data[index : index + 1] == b"0"
    data[index : index + 1] = b"1"
    tampered = tmp_path / "tampered.pdf"
    tampered.write_bytes(bytes(data))
    with pytest.raises(SigningError, match="does not check out"):
        renew_archive_timestamp(tampered, tmp_path / "out2.pdf")
    assert not (tmp_path / "out2.pdf").exists()
