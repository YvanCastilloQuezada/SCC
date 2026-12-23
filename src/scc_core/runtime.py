"""Provider-neutral runtime port for the native CAYU IPC boundary."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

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
