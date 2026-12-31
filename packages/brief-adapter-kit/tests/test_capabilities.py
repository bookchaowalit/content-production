"""Contract with the Central AI Gateway's capability plan (SPEC-007), over real HTTP on this machine."""

from __future__ import annotations

import json
import socket
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest
from brief_adapter_kit import CapabilityClient, GatewayError
from brief_adapter_kit.capabilities import CAPABILITIES_CONTRACT, parse_plan

TOKEN_ENV = "KIT_TEST_READ_TOKEN"
IMAGE = {
    "option": "gateway-openai-image",
    "executor": "gateway",
    "provider": "openai",
    "model": "gpt-image-1.5",
    "model_id": "openai-image",
    "endpoint": "/api/ai/media/requests",
    "estimated_usd": 0.21,
    "commercial_use": "yes",
    "units": 1,
    "unit": "image",
}
LOCAL = {
    "option": "local-sdxl-with-lora",
    "executor": "local",
    "provider": "stabilityai",
    "model": "SDXL",
    "tool": "gen",
    "needs": {"LORA": "a name"},
    "settings": {"COUNT": "1"},
    "estimated_usd": 0,
    "commercial_use": "yes",
}


def answer(selected: Any = None, **over: Any) -> dict[str, Any]:
    base = {
        "contract": CAPABILITIES_CONTRACT,
        "task": "image_generation",
        "status": "selected" if selected else "no_option",
        "selected": selected,
        "alternatives": [],
        "skipped": [{"option": "fal-flux-lora", "reason": "disabled"}],
    }
    return {**base, **over}


class Gateway(ThreadingHTTPServer):
    status = 200
    body: Any = None

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), _Handler)
        self.seen: list[tuple[str, str | None, dict[str, Any]]] = []

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server_port}"


class _Handler(BaseHTTPRequestHandler):
    server: Gateway

    def log_message(self, *_args: Any) -> None:
        pass

    def do_POST(self) -> None:
        sent = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.seen.append((self.path, self.headers.get("Authorization"), sent))
        self.send_response(self.server.status)
        if self.server.status == 302:
            self.send_header("Location", "/elsewhere")
        self.end_headers()
        self.wfile.write(json.dumps(self.server.body).encode())


@pytest.fixture
def gateway(monkeypatch: pytest.MonkeyPatch) -> Iterator[Gateway]:
    monkeypatch.setenv(TOKEN_ENV, "made-up-token")
    server = Gateway()
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server
    server.shutdown()
    server.server_close()


def client(gateway: Gateway) -> CapabilityClient:
    return CapabilityClient(gateway.url, token_env=TOKEN_ENV)


def refused(gateway: Gateway, **wants: Any) -> str:
    with pytest.raises(GatewayError) as error:
        client(gateway).plan("image_generation", **wants)
    return error.value.error_class


def test_the_defaults_are_the_closed_ones(gateway: Gateway) -> None:
    gateway.body = answer()
    plan = client(gateway).plan("image_generation")
    path, auth, sent = gateway.seen[0]
    assert (path, auth) == ("/api/ai/capabilities/plan", "Bearer made-up-token")
    assert sent == {
        "task": "image_generation",
        "policy": "local_only",
        "max_usd": 0,
        "privacy_class": "private",
        "commercial": False,
        "installed": [],
    }
    assert plan.selected is None
    assert plan.skipped == {"fal-flux-lora": "disabled"}


def test_a_local_gateway_is_called_without_the_proxy(gateway: Gateway, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("no_proxy", "NO_PROXY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("http_proxy", "http://127.0.0.1:9")  # nobody answers there
    gateway.body = answer()
    client(gateway).plan("image_generation")
    assert len(gateway.seen) == 1


def test_a_choice_says_how_to_run_it(gateway: Gateway) -> None:
    gateway.body = answer(LOCAL, alternatives=[IMAGE])
    plan = client(gateway).plan(
        "image_generation", policy="economy", max_usd=1, privacy_class="internal", installed=["local-sdxl-with-lora"]
    )
    assert plan.selected is not None
    assert (plan.selected.tool, plan.selected.settings, plan.selected.needs) == ("gen", {"COUNT": "1"}, {"LORA": "a name"})
    assert plan.alternatives[0].model_id == "openai-image"


@pytest.mark.parametrize(
    "wants",
    [
        {},  # local only
        {"policy": "premium", "max_usd": 0.1, "privacy_class": "internal"},
        {"policy": "premium", "max_usd": 1, "privacy_class": "private"},
        {"policy": "custom", "option": "local-sdxl", "max_usd": 1, "privacy_class": "public"},
    ],
)
def test_an_answer_outside_the_limits_is_refused(gateway: Gateway, wants: dict[str, Any]) -> None:
    gateway.body = answer(IMAGE)
    assert refused(gateway, **wants) == "answer_outside_limits"
    gateway.body = answer(LOCAL, alternatives=[IMAGE])
    assert refused(gateway, **wants, installed=["local-sdxl-with-lora"]) == "answer_outside_limits"


def test_a_local_model_that_is_not_here_and_an_unclear_licence_are_refused(gateway: Gateway) -> None:
    gateway.body = answer(LOCAL)
    assert refused(gateway) == "answer_outside_limits"
    gateway.body = answer({**LOCAL, "estimated_usd": 0.1})  # a local model costs nothing
    assert refused(gateway, installed=["local-sdxl-with-lora"]) == "answer_outside_limits"
    gateway.body = answer({**LOCAL, "commercial_use": "check"})
    assert refused(gateway, installed=["local-sdxl-with-lora"], commercial=True) == "answer_outside_limits"


@pytest.mark.parametrize(
    "body",
    [
        [],
        answer(contract="other"),
        answer(task="vision"),
        answer(status="selected"),
        answer({**LOCAL, "estimated_usd": None}),
        answer({**LOCAL, "estimated_usd": True}),
        answer({**LOCAL, "estimated_usd": 10**400}),
        answer({**LOCAL, "estimated_usd": float("nan")}),
        answer({**LOCAL, "executor": "shell"}),
        answer({**LOCAL, "executor": ["local"]}),
        answer(status={}),
        answer({**LOCAL, "settings": {"COUNT": 1}}),
        answer(skipped=["x"]),
    ],
)
def test_a_strange_answer_is_refused(gateway: Gateway, body: Any) -> None:
    gateway.body = body
    assert refused(gateway, installed=["local-sdxl-with-lora"]) == "invalid_response"


@pytest.mark.parametrize(
    ("status", "name"),
    [(302, "gateway_http_302"), (400, "gateway_rejected_request"), (403, "gateway_auth"), (429, "rate_limited"), (500, "gateway_error"), (503, "gateway_unavailable")],
)
def test_errors_are_short_names_and_never_the_body(gateway: Gateway, status: int, name: str) -> None:
    gateway.status, gateway.body = status, {"error": "MARKER"}
    assert refused(gateway) == name
    assert len(gateway.seen) == 1  # a redirect is not followed


def test_a_broken_connection_is_a_short_name_too(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(TOKEN_ENV, "made-up-token")
    with socket.create_server(("127.0.0.1", 0)) as server:

        def answer_nonsense() -> None:
            connection, _ = server.accept()
            with connection:
                connection.recv(65536)
                connection.sendall(b"nonsense\r\n\r\n")

        threading.Thread(target=answer_nonsense, daemon=True).start()
        with pytest.raises(GatewayError, match="network"):
            CapabilityClient(f"http://127.0.0.1:{server.getsockname()[1]}", token_env=TOKEN_ENV).plan("vision")


def test_no_token_or_a_plain_address_sends_nothing(gateway: Gateway, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(TOKEN_ENV)
    assert refused(gateway) == "provider_not_configured"
    for url in ("http://example.test", "https://user:pw@example.test", "https://example.test/path", "file:///etc/passwd", "https://[::1", "https://example.test:abc", ""):
        with pytest.raises(GatewayError, match="invalid_gateway_url"):
            CapabilityClient(url)
    assert gateway.seen == []


def test_custom_needs_an_option_and_only_custom(gateway: Gateway) -> None:
    assert refused(gateway, policy="custom") == "gateway_rejected_request"
    assert refused(gateway, option="local-sdxl") == "gateway_rejected_request"
    assert gateway.seen == []


def test_parse_plan_refuses_what_is_not_json() -> None:
    for body in (b"<html>", b"\xff", b"1" * 5000, b"[" * 200_000):
        with pytest.raises(GatewayError, match="invalid_response"):
            parse_plan(body, {"task": "x"})
