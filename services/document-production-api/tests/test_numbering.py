"""Running document numbers: assigned by the job runner from a series, bound to the idempotency key."""

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import date

import pytest
from document_ir import DocumentRequest, NumberingInput, validate_request
from document_production import jobs
from document_production.job_store import JobStore
from document_production.numbering import format_document_number, numbering_period
from document_production.recipe import RequestValidationError, build_document_ir
from test_recipe import sample_request


def numbered(series: str = "INV", **overrides):
    request = sample_request(**overrides)
    request.pop("document_id")
    request["numbering"] = {"series": series}
    return request


def ir_of(result) -> dict:
    return json.loads((result.manifest_path.parent / "ir.json").read_text(encoding="utf-8"))


def test_number_format_follows_the_locale_and_reset():
    issued = date(2026, 9, 22)
    yearly = NumberingInput(series="INV")
    assert format_document_number(yearly, issued, "th-TH", 1) == "INV-2569-0001"
    assert format_document_number(yearly, issued, "en-US", 12) == "INV-2026-0012"
    assert format_document_number(yearly, issued, "th-TH", 10000) == "INV-2569-10000"
    never = NumberingInput(series="QT", reset="never")
    assert format_document_number(never, issued, "th-TH", 7) == "QT-0007"
    assert numbering_period(yearly, issued) == "2026"
    assert numbering_period(never, issued) == "all"


def test_exactly_one_of_document_id_and_numbering():
    both = sample_request(numbering={"series": "INV"})
    assert [issue.code for issue in validate_request(both)] == ["document_id_and_numbering"]
    neither = sample_request()
    neither.pop("document_id")
    assert [issue.code for issue in validate_request(neither)] == ["document_id_required"]
    with pytest.raises(RequestValidationError) as error:
        build_document_ir(numbered())
    assert [issue.code for issue in error.value.issues] == ["document_number_not_assigned"]


def test_requests_dump_only_the_fields_they_use():
    assert "numbering" not in DocumentRequest.model_validate(sample_request()).model_dump(mode="json")
    dumped = DocumentRequest.model_validate(numbered()).model_dump(mode="json")
    assert "document_id" not in dumped
    assert dumped["numbering"] == {"series": "INV", "reset": "yearly"}


def test_jobs_get_consecutive_numbers_and_a_replay_keeps_its_number(tmp_path):
    first = jobs.run_invoice_job(numbered(), tmp_path, "job-1")
    second = jobs.run_invoice_job(numbered(), tmp_path, "job-2")
    replay = jobs.run_invoice_job(numbered(), tmp_path, "job-1")
    assert [first.status, second.status, replay.status] == ["accepted"] * 3
    assert ir_of(first)["document_id"] == "INV-2569-0001"
    assert ir_of(second)["document_id"] == "INV-2569-0002"
    assert first.metadata["numbering"] == {"series": "INV", "sequence": 1, "document_id": "INV-2569-0001"}
    assert replay.job_id == first.job_id
    assert replay.metadata["numbering"]["document_id"] == "INV-2569-0001"


def test_series_and_years_count_separately(tmp_path):
    assert ir_of(jobs.run_invoice_job(numbered(), tmp_path, "a"))["document_id"] == "INV-2569-0001"
    assert ir_of(jobs.run_invoice_job(numbered("QT", template_id="quotation"), tmp_path, "b"))["document_id"] == "QT-2569-0001"
    next_year = numbered(issue_date="2027-01-05")
    assert ir_of(jobs.run_invoice_job(next_year, tmp_path, "c"))["document_id"] == "INV-2570-0001"
    assert ir_of(jobs.run_invoice_job(numbered(), tmp_path, "d"))["document_id"] == "INV-2569-0002"


def test_a_failed_job_gives_its_number_back(tmp_path, monkeypatch):
    real_render = jobs.render_document

    def broken(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(jobs, "render_document", broken)
    failed = jobs.run_invoice_job(numbered(), tmp_path, "fails")
    assert failed.status == "failed"
    monkeypatch.setattr(jobs, "render_document", real_render)
    after = jobs.run_invoice_job(numbered(), tmp_path, "next")
    assert ir_of(after)["document_id"] == "INV-2569-0001"


def test_a_failed_number_with_later_numbers_is_kept_for_its_retry(tmp_path):
    store = JobStore(tmp_path)
    fmt = str
    assert store.assign_number(key_hash="k1", series="INV", period="2026", format_number=fmt) == (1, "1")
    assert store.assign_number(key_hash="k2", series="INV", period="2026", format_number=fmt) == (2, "2")
    assert store.release_number("k1") is False
    assert store.assign_number(key_hash="k1", series="INV", period="2026", format_number=fmt) == (1, "1")
    assert store.release_number("k2") is True
    assert store.assign_number(key_hash="k3", series="INV", period="2026", format_number=fmt) == (2, "2")


def test_numbers_stay_unique_when_jobs_ask_at_the_same_time(tmp_path):
    JobStore(tmp_path)

    def take(index: int) -> int:
        return JobStore(tmp_path).assign_number(key_hash=f"key-{index}", series="INV", period="2026", format_number=str)[0]

    with ThreadPoolExecutor(max_workers=8) as pool:
        sequences = list(pool.map(take, range(40)))
    assert sorted(sequences) == list(range(1, 41))
