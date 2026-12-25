"""Provider-neutral runtime port for the native CAYU IPC boundary."""

from __future__ import annotations

import base64
import hashlib
import json
from dataclasses import dataclass
from typing import Any, Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import Request, urlopen

from .errors import RuntimeUnavailableError, ValidationError
from .models import OperationRequest
from .cayu_result_store import get_execution


@dataclass(frozen=True, slots=True)
class RuntimeSubmission:
    runtime_name: str
    runtime_execution_id: str
    status: str


class RuntimeAdapter(Protocol):
    @property
    def runtime_name(self) -> str: ...

    def submit(self, request: OperationRequest) -> RuntimeSubmission: ...

    def inspect(self, runtime_execution_id: str) -> dict[str, Any]: ...


class CayuTransport(Protocol):
    """Transport contract implemented by the native CAYU IPC client."""

    def submit_task(self, payload: dict[str, Any]) -> dict[str, Any]: ...

    def inspect_task(self, runtime_execution_id: str) -> dict[str, Any]: ...


class CayuOpportunityHTTPTransport:
    """Authenticated read-only transport for SCC-governed CAYU opportunity tasks."""

    def __init__(
        self, *, base_url: str, bearer_token: str,
        timeout_seconds: float = 15.0, max_response_bytes: int = 1_048_576,
        allow_insecure_internal_http: bool = False,
    ) -> None:
        parsed = urlsplit(base_url.rstrip("/"))
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ValidationError("CAYU opportunity base_url must be absolute HTTP(S)")
        loopback = parsed.hostname in {"localhost", "127.0.0.1", "::1"}
        if parsed.scheme == "http" and not (loopback or allow_insecure_internal_http):
            raise ValidationError("Remote CAYU readback requires HTTPS or explicit internal HTTP opt-in")
        if not isinstance(bearer_token, str) or not bearer_token.strip():
            raise ValidationError("CAYU opportunity bearer token is required")
        if timeout_seconds <= 0 or max_response_bytes < 1:
            raise ValidationError("CAYU HTTP limits must be positive")
        self._base_url = base_url.rstrip("/")
        self._token = bearer_token
        self._timeout = float(timeout_seconds)
        self._max_response_bytes = max_response_bytes

    def _get(self, path: str) -> dict[str, Any]:
        request = Request(
            f"{self._base_url}{path}",
            headers={"Authorization": f"Bearer {self._token}", "Accept": "application/json"},
            method="GET",
        )
        try:
            with urlopen(request, timeout=self._timeout) as response:
                raw = response.read(self._max_response_bytes + 1)
        except HTTPError as exc:
            raise RuntimeUnavailableError(f"CAYU opportunity readback returned HTTP {exc.code}") from None
        except (URLError, TimeoutError, OSError) as exc:
            raise RuntimeUnavailableError(f"CAYU opportunity readback failed: {type(exc).__name__}") from None
        if len(raw) > self._max_response_bytes:
            raise RuntimeUnavailableError("CAYU opportunity readback exceeded response limit")
        try:
            value = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise RuntimeUnavailableError("CAYU opportunity readback returned invalid JSON") from None
        if not isinstance(value, dict):
            raise RuntimeUnavailableError("CAYU opportunity readback must be a JSON object")
        return value

    def inspect_task(self, runtime_execution_id: str) -> dict[str, Any]:
        if not isinstance(runtime_execution_id, str) or not runtime_execution_id.strip():
            raise ValidationError("runtime_execution_id cannot be empty")
        return self._get(
            f"/internal/scc/opportunity-evaluations/{quote(runtime_execution_id, safe='')}"
        )

    def read_artifact(self, runtime_execution_id: str, artifact_id: str) -> dict[str, Any]:
        if not isinstance(runtime_execution_id, str) or not runtime_execution_id.strip():
            raise ValidationError("runtime_execution_id cannot be empty")
        if not isinstance(artifact_id, str) or not artifact_id.strip():
            raise ValidationError("artifact_id cannot be empty")
        result = self._get(
            f"/internal/scc/opportunity-evaluations/{quote(runtime_execution_id, safe='')}"
            f"/artifacts/{quote(artifact_id, safe='')}"
        )
        encoded = result.pop("content_base64", None)
        if not isinstance(encoded, str):
            raise RuntimeUnavailableError("CAYU artifact response omitted content bytes")
        try:
            content = base64.b64decode(encoded, validate=True)
        except (ValueError, TypeError):
            raise RuntimeUnavailableError("CAYU artifact response contains invalid base64") from None
        digest = hashlib.sha256(content).hexdigest()
        if result.get("content_digest_sha256") != digest:
            raise RuntimeUnavailableError("CAYU artifact response digest mismatch")
        return {**result, "content_bytes": content}


class CayuRuntimeAdapter:
    """Maps native CAYU task records into SCC's provider-neutral operation model."""

    _STATUS_MAP = {
        "pending": "QUEUED",
        "waiting_dependencies": "QUEUED",
        "waiting_group": "QUEUED",
        "claimed": "RUNNING",
        "running": "RUNNING",
        "completed": "SUCCEEDED",
        "failed": "FAILED",
        "cancelled": "CANCELLED",
    }

    def __init__(self, transport: CayuTransport | None = None) -> None:
        self._transport = transport

    @property
    def runtime_name(self) -> str:
        return "cayu"

    def _require_transport(self) -> CayuTransport:
        if self._transport is None:
            raise RuntimeUnavailableError(
                "CAYU native IPC transport is not configured; no runtime call was attempted"
            )
        return self._transport

    def submit(self, request: OperationRequest) -> RuntimeSubmission:
        result = self._require_transport().submit_task({
            "operation_id": request.operation_id,
            "project_id": request.project_id,
            "task_id": request.task_id,
            "actor_id": request.actor_id,
            "action": request.action,
            "payload": request.payload,
            "payload_digest": request.payload_digest,
        })
        execution_id = result.get("runtime_execution_id")
        status = result.get("status")
        if not isinstance(execution_id, str) or not execution_id:
            raise RuntimeUnavailableError("CAYU native response omitted task identity")
        if not isinstance(status, str) or not status:
            raise RuntimeUnavailableError("CAYU native response omitted status")
        normalized = self._STATUS_MAP.get(status, "UNKNOWN")
        return RuntimeSubmission("cayu", execution_id, normalized)

    def inspect(self, runtime_execution_id: str) -> dict[str, Any]:
        if not isinstance(runtime_execution_id, str) or not runtime_execution_id.strip():
            raise ValidationError("runtime_execution_id cannot be empty")
        result = self._require_transport().inspect_task(runtime_execution_id)
        if not isinstance(result, dict):
            raise RuntimeUnavailableError("CAYU inspect response must be an object")
        status = result.get("status")
        if isinstance(status, str):
            result = {**result, "scc_status": self._STATUS_MAP.get(status, "UNKNOWN")}
        durable_result = get_execution(runtime_execution_id)
        if durable_result is not None:
            result = {**result, "scc_execution": durable_result}
        return result
