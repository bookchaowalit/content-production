"""Plan, generate and build over real HTTP against a stand-in gateway: a brief becomes a workbook a person can edit.

No outside service, no money: the gateway is this process and its model answers are fixed.
"""

from __future__ import annotations

import json
import re
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from xml.etree import ElementTree
from zipfile import ZipFile

import pytest

from book_production_platform.brief_adapter_kit import CapabilityClient
from book_production_platform.cli import main

ROOT = Path(__file__).resolve().parents[1]
DATASETS = ROOT / "tests" / "spreadsheet_production" / "fixtures" / "eval_xls_brief40_datasets.json"
COVERAGE = ROOT / "docs" / "AI-CAPABILITY-COVERAGE.md"
MAIN = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
READ, WRITE = "E2E_READ_TOKEN", "E2E_WRITE_TOKEN"
REPLY = {
    "template_id": "sales-summary",
    "mapping": {"Order Date": "date", "Region": "category", "Amount": "amount", "Qty": "quantity"},
    "intents": [
        {"intent": "sum", "column": "amount"},
        {"intent": "group-by", "group_column": "category", "aggregate": "sum", "column": "amount"},
    ],
    "missing": [],
}


class Gateway(ThreadingHTTPServer):
    switched_on = True

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), _Handler)
        self.seen: list[tuple[str, str | None, dict[str, Any]]] = []


class _Handler(BaseHTTPRequestHandler):
    server: Gateway

    def log_message(self, *_args: Any) -> None:
        pass

    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.seen.append((self.path, self.headers.get("Authorization"), body))
        self.send_response(200)
        self.end_headers()
        answer = self._plan(body) if self.path.endswith("/plan") else self._generate()
        self.wfile.write(json.dumps(answer).encode())

    def _plan(self, body: dict[str, Any]) -> dict[str, Any]:
        on = self.server.switched_on
        option = {
            "option": "gateway-text-balanced",
            "executor": "gateway",
            "provider": "stand-in",
            "model": "stand-in-model",
            "variant": "balanced",
            "endpoint": "/api/ai/generate",
            "estimated_usd": 0.01,
            "commercial_use": "yes",
        }
        return {
            "contract": "solo-empire.ai-capabilities.v1",
            "task": body["task"],
            "status": "selected" if on else "no_option",
            "selected": option if on else None,
            "alternatives": [],
            "skipped": [] if on else [{"option": "gateway-text-balanced", "reason": "budget"}],
        }

    def _generate(self) -> dict[str, Any]:
        return {
            "contract": "solo-empire.ai-gateway.v1",
            "status": "success",
            "content": json.dumps(REPLY),
            "output_trust": "untrusted_model_output",
            "model": "stand-in-model",
            "usage": {"input_tokens": 700, "output_tokens": 90, "source": "provider"},
        }


@pytest.fixture
def gateway(monkeypatch: pytest.MonkeyPatch) -> Iterator[Gateway]:
    monkeypatch.setenv(READ, "made-up-read-token")
    monkeypatch.setenv(WRITE, "made-up-write-token")
    server = Gateway()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


def brief_to_workbook(gateway: Gateway, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> dict[str, Any] | None:
    url = f"http://127.0.0.1:{gateway.server_port}"
    plan = CapabilityClient(url, token_env=READ).plan(
        "text_generation", policy="balanced", max_usd=0.05, privacy_class="internal"
    )
    if plan.selected is None or plan.selected.endpoint != "/api/ai/generate":
        return None
    config = tmp_path / "provider.json"
    config.write_text(
        json.dumps(
            {
                "schema_version": "spreadsheet-provider-config.v1",
                "mode": "live",
                "gateway_url": url,
                "token_env": WRITE,
                "profile": plan.selected.variant,
                "rate_card": {"version": "test-card-1", "input_usd_per_1k": "0.001", "output_usd_per_1k": "0.002"},
                "caps": {"per_job_usd": "0.05", "per_day_usd": "1.00", "per_month_usd": "10.00"},
                "approval": {"approved_by": "test-owner", "approved_on": "2026-12-25"},
            }
        ),
        encoding="utf-8",
    )
    sales = json.loads(DATASETS.read_text(encoding="utf-8"))["sales-en"]
    envelope = tmp_path / "brief.json"
    brief = "Sales summary with the total Amount and the total for each Region."
    envelope.write_text(
        json.dumps({"workbook_id": "e2e", "brief": brief, "locale": "en-US", "dataset": {"name": "sales", **sales}}),
        encoding="utf-8",
    )
    code = main(
        ["spreadsheet", "brief", "--input", str(envelope), "--provider-config", str(config), "--output", str(tmp_path / "out")]
        + ["--budget-root", str(tmp_path / "budget"), "--idempotency-key", "e2e"]
    )
    result: dict[str, Any] = json.loads(capsys.readouterr().out)
    assert code == 0, result
    return result


def test_a_brief_becomes_a_workbook_that_can_be_edited(
    gateway: Gateway, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    result = brief_to_workbook(gateway, tmp_path, capsys)
    assert result is not None
    assert result["job"]["status"] == "accepted"
    assert result["proposal"]["model_calls"] == 1

    (plan_path, plan_auth, _), (path, auth, sent) = gateway.seen
    assert (plan_path, plan_auth) == ("/api/ai/capabilities/plan", "Bearer made-up-read-token")
    assert (path, auth) == ("/api/ai/generate", "Bearer made-up-write-token")
    assert (sent["profile"], sent["privacy_class"]) == ("balanced", "internal")

    file = Path(result["job"]["manifest_path"]).parent / "workbook.xlsx"
    with ZipFile(file) as book:
        sheets = [ElementTree.fromstring(book.read(n)) for n in book.namelist() if n.startswith("xl/worksheets/sheet")]
    formulas = [f.text for sheet in sheets for f in sheet.iter(f"{MAIN}f")]
    assert any("SUM" in (f or "") for f in formulas), "the totals must be live formulas, not pasted numbers"
    assert not any(True for sheet in sheets for _ in sheet.iter(f"{MAIN}sheetProtection"))

    for made in (p for p in tmp_path.rglob("*") if p.is_file()):
        assert b"made-up-" not in made.read_bytes(), made.name


def test_no_option_means_no_model_call(gateway: Gateway, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    gateway.switched_on = False
    assert brief_to_workbook(gateway, tmp_path, capsys) is None
    assert [path for path, _, _ in gateway.seen] == ["/api/ai/capabilities/plan"]
    assert not (tmp_path / "out").exists()


def test_ai_plan_command(gateway: Gateway, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    args = ["ai", "plan", "text_generation", "--gateway-url", f"http://127.0.0.1:{gateway.server_port}", "--token-env", READ]
    paid = ["--policy", "balanced", "--max-usd", "0.05", "--privacy", "internal"]
    assert main([*args, *paid]) == 0
    assert json.loads(capsys.readouterr().out)["selected"]["option"] == "gateway-text-balanced"
    assert main(args) == 2  # local only was asked: the stand-in's paid answer is refused
    assert json.loads(capsys.readouterr().err)["error"] == "answer_outside_limits"
    gateway.switched_on = False
    assert main([*args, *paid]) == 4
    monkeypatch.delenv(READ)
    assert main([*args, *paid]) == 2


def test_the_coverage_table_names_every_tool_once() -> None:
    catalog = (ROOT / "catalog" / "production-tools.yaml").read_text(encoding="utf-8")
    tools = re.findall(r"^  - id: (\S+)$", catalog, flags=re.MULTILINE)
    rows = re.findall(r"^\| `([^`]+)` \|", COVERAGE.read_text(encoding="utf-8"), flags=re.MULTILINE)
    assert tools
    assert sorted(rows) == sorted(tools)
