"""Which model may do an AI task: a question to the Central AI Gateway (SPEC-007).

``POST {gateway_url}/api/ai/capabilities/plan`` answers with one option inside the limits given, or
with the reason each option was skipped. A plan is metadata: it starts nothing, costs nothing and
carries no brief, file or prompt. The defaults are the closed ones: local options only, private
data, no money. The bearer token (scope ``api:read``) comes from the environment variable named by
the caller; error bodies are never returned or logged.
"""

from __future__ import annotations

import http.client
import ipaddress
import json
import os
import re
import urllib.error
import urllib.request
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Literal
from urllib.parse import urlsplit

from .transport import GatewayError

CAPABILITIES_CONTRACT = "solo-empire.ai-capabilities.v1"
DEFAULT_READ_TOKEN_ENV = "AI_GATEWAY_API_READ_TOKEN"
MAX_RESPONSE_BYTES = 1_000_000
MAX_USD = 1_000_000  # above this a price is a broken answer
Policy = Literal["local_only", "economy", "balanced", "premium", "custom"]
PrivacyClass = Literal["public", "internal", "private", "restricted"]
Executor = Literal["local", "gateway", "external"]
_EXECUTORS = ("local", "gateway", "external")
_STATUSES = ("selected", "no_option", "unsupported")


@dataclass(frozen=True)
class CapabilityChoice:
    """One option the gateway allows, with what is needed to run it."""

    option: str
    executor: Executor
    provider: str
    model: str
    estimated_usd: float
    tool: str | None = None
    endpoint: str | None = None
    variant: str | None = None
    model_id: str | None = None
    settings: dict[str, str] = field(default_factory=dict)
    needs: dict[str, str] = field(default_factory=dict)
    commercial_use: str = "check"


@dataclass(frozen=True)
class CapabilityPlan:
    task: str
    status: str
    selected: CapabilityChoice | None
    alternatives: tuple[CapabilityChoice, ...]
    skipped: dict[str, str]


def _gateway_origin(url: str) -> str:
    """The token goes to an https origin, or to this machine."""

    try:
        parts = urlsplit(url)
        host, _ = parts.hostname or "", parts.port
    except ValueError:
        raise GatewayError("invalid_gateway_url") from None
    try:
        local = ipaddress.ip_address(host).is_loopback
    except ValueError:
        local = host == "localhost"
    plain = not (parts.username or parts.password or parts.query or parts.fragment) and parts.path in {"", "/"}
    if not host or not plain or not (parts.scheme == "https" or (parts.scheme == "http" and local)):
        raise GatewayError("invalid_gateway_url")
    return f"{parts.scheme}://{parts.netloc}"


def _text(raw: dict[str, Any], key: str) -> str | None:
    value = raw.get(key)
    return value if isinstance(value, str) and value else None


def _texts(raw: Any) -> dict[str, str]:
    if raw is None:
        return {}
    if not isinstance(raw, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in raw.items()):
        raise GatewayError("invalid_response")
    return dict(raw)


def _choice(raw: Any) -> CapabilityChoice:
    if not isinstance(raw, dict):
        raise GatewayError("invalid_response")
    option, provider, model = (_text(raw, key) for key in ("option", "provider", "model"))
    executor, usd = raw.get("executor"), raw.get("estimated_usd")
    if (
        option is None
        or provider is None
        or model is None
        or executor not in _EXECUTORS
        or isinstance(usd, bool)
        or not isinstance(usd, int | float)
        or not 0 <= usd <= MAX_USD
    ):
        raise GatewayError("invalid_response")
    return CapabilityChoice(
        option=option,
        executor=executor,
        provider=provider,
        model=model,
        estimated_usd=float(usd),
        tool=_text(raw, "tool"),
        endpoint=_text(raw, "endpoint"),
        variant=_text(raw, "variant"),
        model_id=_text(raw, "model_id"),
        settings=_texts(raw.get("settings")),
        needs=_texts(raw.get("needs")),
        commercial_use=_text(raw, "commercial_use") or "check",
    )


def parse_plan(body: bytes, request: dict[str, Any]) -> CapabilityPlan:
    """Read an answer and refuse one that is outside what was asked for."""

    try:
        data = json.loads(body.decode("utf-8"))
    except (ValueError, RecursionError):  # not text, not JSON, a number too long or nested too deep
        raise GatewayError("invalid_response") from None
    if not isinstance(data, dict) or data.get("contract") != CAPABILITIES_CONTRACT or data.get("task") != request["task"]:
        raise GatewayError("invalid_response")
    status, alternatives, skipped = data.get("status"), data.get("alternatives"), data.get("skipped")
    if status not in _STATUSES or not isinstance(alternatives, list) or not isinstance(skipped, list):
        raise GatewayError("invalid_response")
    selected = _choice(data["selected"]) if data.get("selected") is not None else None
    if (status == "selected") != (selected is not None):
        raise GatewayError("invalid_response")
    others = tuple(_choice(raw) for raw in alternatives)
    for choice in (selected, *others):
        if choice is not None and not _allowed(choice, request):
            raise GatewayError("answer_outside_limits")
    reasons: dict[str, str] = {}
    for raw in skipped:
        if not isinstance(raw, dict) or not isinstance(raw.get("option"), str) or not isinstance(raw.get("reason"), str):
            raise GatewayError("invalid_response")
        reasons[raw["option"]] = raw["reason"]
    return CapabilityPlan(request["task"], str(status), selected, others, reasons)


def _allowed(choice: CapabilityChoice, request: dict[str, Any]) -> bool:
    """The caller's own limits, checked again here: a wrong answer must not spend or leak."""

    if request["policy"] == "custom" and choice.option != request["option"]:
        return False
    if request["commercial"] and choice.commercial_use != "yes":
        return False
    if choice.executor == "local":
        return choice.option in request["installed"] and choice.estimated_usd == 0
    return (
        request["policy"] != "local_only"
        and request["privacy_class"] in {"public", "internal"}
        and choice.estimated_usd <= request["max_usd"]
        and request["max_usd"] > 0
    )


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect would carry the token to another address."""

    def redirect_request(self, *_args: Any, **_kwargs: Any) -> None:
        return None


class CapabilityClient:
    """Ask one gateway which option may run a task."""

    def __init__(self, gateway_url: str, *, token_env: str = DEFAULT_READ_TOKEN_ENV, timeout_seconds: float = 15) -> None:
        if not re.fullmatch(r"[A-Z][A-Z0-9_]{2,63}", token_env):
            raise GatewayError("provider_not_configured")
        self._endpoint = f"{_gateway_origin(gateway_url)}/api/ai/capabilities/plan"
        self._token_env = token_env
        self._timeout = timeout_seconds

    def plan(
        self,
        task: str,
        *,
        policy: Policy = "local_only",
        option: str | None = None,
        units: float | None = None,
        max_usd: float = 0,
        privacy_class: PrivacyClass = "private",
        commercial: bool = False,
        installed: Sequence[str] = (),
    ) -> CapabilityPlan:
        """``installed``: the gateway's ids of the local options this machine can run."""

        token = os.environ.get(self._token_env, "").strip()
        if not token:
            raise GatewayError("provider_not_configured")
        request: dict[str, Any] = {
            "task": task,
            "policy": policy,
            "max_usd": max_usd,
            "privacy_class": privacy_class,
            "commercial": commercial,
            "installed": list(installed),
        }
        if option is not None:
            request["option"] = option
        if units is not None:
            request["units"] = units
        if (policy == "custom") != (option is not None):
            raise GatewayError("gateway_rejected_request")
        call = urllib.request.Request(
            self._endpoint,
            data=json.dumps(request).encode("utf-8"),
            method="POST",
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json", "Accept": "application/json"},
        )
        # A plain-http call stays on this machine: a proxy would read the token.
        direct = [urllib.request.ProxyHandler({})] if self._endpoint.startswith("http:") else []
        try:
            with urllib.request.build_opener(*direct, _NoRedirect).open(call, timeout=self._timeout) as response:
                body = response.read(MAX_RESPONSE_BYTES + 1)
        except urllib.error.HTTPError as exc:
            exc.close()
            raise GatewayError(_error_class(exc.code)) from None
        except (OSError, ValueError, http.client.HTTPException):
            raise GatewayError("network") from None
        if len(body) > MAX_RESPONSE_BYTES:
            raise GatewayError("response_too_large")
        return parse_plan(body, request)


def _error_class(code: int) -> str:
    named = {400: "gateway_rejected_request", 401: "gateway_auth", 403: "gateway_auth", 429: "rate_limited", 503: "gateway_unavailable"}
    return named.get(code) or ("gateway_error" if code >= 500 else f"gateway_http_{code}")


__all__ = [
    "CAPABILITIES_CONTRACT",
    "CapabilityChoice",
    "CapabilityClient",
    "CapabilityPlan",
    "parse_plan",
]
