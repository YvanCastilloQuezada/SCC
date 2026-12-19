"""Provider-neutral runtime port and verified Cayu 0.27 HTTP boundary."""

from __future__ import annotations

import base64
import hashlib
import json
from dataclasses import dataclass
from typing import Any, Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import quote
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
    """Transport port to the verified Cayu task control-plane API."""

    def submit_task(self, payload: dict[str, Any]) -> dict[str, Any]: ...

    def inspect_task(self, runtime_execution_id: str) -> dict[str, Any]: ...


class CayuHTTPTransport:
    """HTTP transport for Cayu's declared-task API.

    Cayu 0.27.0 contract:
      POST {api_prefix}/tasks
        {"operation_id": "...", "type": "...", "input": {...}}
        -> {"task_id": "..."}
      GET {api_prefix}/tasks/{task_id}
        -> task detail with id/status.

    The Cayu application must register the configured task type and start its
    worker. Supports either Bearer authentication (for a configured trusted
    identity provider) or HTTP Basic authentication (for Cayu BasicAuth).
    Credentials are held only in memory and are never included in exceptions.
    """

    def __init__(
        self,
        *,
        base_url: str,
        bearer_token: str | None = None,
        basic_username: str | None = None,
        basic_password: str | None = None,
        task_type: str,
        api_prefix: str = "/api",
        timeout_seconds: float = 15.0,
        max_response_bytes: int = 1_048_576,
    ) -> None:
        if not base_url.startswith(("http://", "https://")):
            raise ValidationError("Cayu base_url must use http or https")
        bearer_configured = isinstance(bearer_token, str) and bool(bearer_token.strip())
        basic_configured = (
            isinstance(basic_username, str) and bool(basic_username.strip())
            and isinstance(basic_password, str) and bool(basic_password.strip())
        )
        if bearer_configured == basic_configured:
            raise ValidationError(
                "Configure exactly one Cayu authentication mode: Bearer or Basic"
            )
        if not task_type.strip():
            raise ValidationError("Cayu task_type cannot be empty")
        if not api_prefix.startswith("/") or api_prefix.endswith("/"):
            raise ValidationError("api_prefix must start with '/' and omit trailing '/'")
        if timeout_seconds <= 0 or max_response_bytes < 1:
            raise ValidationError("Cayu HTTP limits must be positive")
        self._base_url = base_url.rstrip("/")
        self._auth_header = (
            f"Bearer {bearer_token}"
            if bearer_configured
            else "Basic " + base64.b64encode(
                f"{basic_username}:{basic_password}".encode("utf-8")
            ).decode("ascii")
        )
        self._task_type = task_type
        self._api_prefix = api_prefix
        self._timeout = timeout_seconds
        self._max_response_bytes = max_response_bytes

    def _request(self, method: str, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        encoded = None if body is None else json.dumps(
            body, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        ).encode("utf-8")
        request = Request(
            f"{self._base_url}{self._api_prefix}{path}",
            data=encoded,
            method=method,
            headers={
                "Authorization": self._auth_header,
                "Accept": "application/json",
                **({"Content-Type": "application/json"} if encoded is not None else {}),
            },
        )
        try:
            with urlopen(request, timeout=self._timeout) as response:
                raw = response.read(self._max_response_bytes + 1)
        except HTTPError as exc:
            # Do not echo response bodies: they can contain user input or secrets.
            raise RuntimeUnavailableError(
                f"Cayu API returned HTTP {exc.code} for {method} {path}"
            ) from None
        except (URLError, TimeoutError, OSError) as exc:
            raise RuntimeUnavailableError(
                f"Cayu API transport failed for {method} {path}: {type(exc).__name__}"
            ) from None
        if len(raw) > self._max_response_bytes:
            raise RuntimeUnavailableError("Cayu API response exceeded configured byte limit")
        try:
            decoded = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise RuntimeUnavailableError("Cayu API returned invalid JSON") from None
        if not isinstance(decoded, dict):
            raise RuntimeUnavailableError("Cayu API response must be a JSON object")
        return decoded

    def submit_task(self, payload: dict[str, Any]) -> dict[str, Any]:
        operation_id = payload.get("operation_id")
        if not isinstance(operation_id, str) or not operation_id:
            raise ValidationError("Cayu task submission requires operation_id")
        task_input = {
            "scc": {
                "operation_id": operation_id,
                "project_id": payload.get("project_id"),
                "task_id": payload.get("task_id"),
                "actor_id": payload.get("actor_id"),
                "action": payload.get("action"),
                "payload_digest": payload.get("payload_digest"),
            },
            "request": payload.get("payload"),
        }
        catalog = self._request("GET", "/task-types")
        declarations = catalog.get("task_types")
        if not isinstance(declarations, list):
            raise RuntimeUnavailableError("Cayu task-type catalog has an invalid shape")
        if not any(
            isinstance(item, dict) and item.get("name") == self._task_type
            for item in declarations
        ):
            raise ValidationError(
                f"Configured Cayu task type is not declared: {self._task_type}"
            )
        created = self._request("POST", "/tasks", {
            "operation_id": operation_id,
            "type": self._task_type,
            "input": task_input,
        })
        task_id = created.get("task_id")
        if not isinstance(task_id, str) or not task_id:
            raise RuntimeUnavailableError("Cayu task creation response omitted task_id")
        observed = self.inspect_task(task_id)
        status = observed.get("status")
        if not isinstance(status, str) or not status:
            raise RuntimeUnavailableError("Cayu task detail omitted status")
        return {"runtime_execution_id": task_id, "status": status}

    def inspect_task(self, runtime_execution_id: str) -> dict[str, Any]:
        if not runtime_execution_id.strip():
            raise ValidationError("runtime_execution_id cannot be empty")
        return self._request("GET", f"/tasks/{quote(runtime_execution_id, safe='')}")


class CayuOpportunityHTTPTransport:
    """Authenticated read-only transport for SCC-governed CAYU opportunity tasks."""

    def __init__(
        self,
        *,
        base_url: str,
        bearer_token: str,
        timeout_seconds: float = 15.0,
        max_response_bytes: int = 1_048_576,
        allow_insecure_internal_http: bool = False,
    ) -> None:
        from urllib.parse import urlsplit

        parsed = urlsplit(base_url.rstrip("/"))
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ValidationError("CAYU opportunity base_url must be absolute HTTP(S)")
        loopback = parsed.hostname in {"localhost", "127.0.0.1", "::1"}
        if parsed.scheme == "http" and not (
            loopback or allow_insecure_internal_http
        ):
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
            headers={
                "Authorization": f"Bearer {self._token}",
                "Accept": "application/json",
            },
            method="GET",
        )
        try:
            with urlopen(request, timeout=self._timeout) as response:
                raw = response.read(self._max_response_bytes + 1)
        except HTTPError as exc:
            raise RuntimeUnavailableError(
                f"CAYU opportunity readback returned HTTP {exc.code}"
            ) from None
        except (URLError, TimeoutError, OSError) as exc:
            raise RuntimeUnavailableError(
                f"CAYU opportunity readback failed: {type(exc).__name__}"
            ) from None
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
    """Maps Cayu durable task records into SCC's provider-neutral operation model."""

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
                "Cayu transport is not configured; no runtime call was attempted"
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
        execution_id = result.get("runtime_execution_id") or result.get("task_id")
        status = result.get("status")
        if not isinstance(execution_id, str) or not execution_id:
            raise RuntimeUnavailableError("Cayu response omitted task identity")
        if not isinstance(status, str) or not status:
            raise RuntimeUnavailableError("Cayu response omitted status")
        normalized = self._STATUS_MAP.get(status, "UNKNOWN")
        return RuntimeSubmission("cayu", execution_id, normalized)

    def inspect(self, runtime_execution_id: str) -> dict[str, Any]:
        if not runtime_execution_id.strip():
            raise ValidationError("runtime_execution_id cannot be empty")
        result = self._require_transport().inspect_task(runtime_execution_id)
        if not isinstance(result, dict):
            raise RuntimeUnavailableError("Cayu inspect response must be an object")
        status = result.get("status")
        if isinstance(status, str):
            result = {**result, "scc_status": self._STATUS_MAP.get(status, "UNKNOWN")}
        durable_result = get_execution(runtime_execution_id)
        if durable_result is not None:
            result = {**result, "scc_execution": durable_result}
        return result
