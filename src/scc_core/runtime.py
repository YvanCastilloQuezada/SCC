"""Provider-neutral runtime port and explicit Cayu adapter boundary."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

from .errors import RuntimeUnavailableError
from .models import OperationRequest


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
    """Transport port to be implemented against a verified Cayu API/client."""

    def submit_task(self, payload: dict[str, Any]) -> dict[str, Any]: ...

    def inspect_task(self, runtime_execution_id: str) -> dict[str, Any]: ...


class CayuRuntimeAdapter:
    """Cayu adapter shell.

    Deliberately requires an injected transport. The concrete Cayu 0.27.0
    transport must be implemented only after pinning and testing the exact
    upstream API surface. This prevents guessed endpoint/method integration.
    """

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
        execution_id = result.get("runtime_execution_id")
        status = result.get("status")
        if not isinstance(execution_id, str) or not execution_id:
            raise RuntimeUnavailableError("Cayu response omitted runtime_execution_id")
        if not isinstance(status, str) or not status:
            raise RuntimeUnavailableError("Cayu response omitted status")
        return RuntimeSubmission("cayu", execution_id, status)

    def inspect(self, runtime_execution_id: str) -> dict[str, Any]:
        if not runtime_execution_id.strip():
            raise ValueError("runtime_execution_id cannot be empty")
        result = self._require_transport().inspect_task(runtime_execution_id)
        if not isinstance(result, dict):
            raise RuntimeUnavailableError("Cayu inspect response must be an object")
        return result
