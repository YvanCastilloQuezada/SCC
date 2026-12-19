from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
from collections.abc import Mapping
from typing import Any


TERMINAL_STATUSES = {"SUCCEEDED", "FAILED", "CANCELLED"}

_TERMINAL_MAP = {
    "completed": "SUCCEEDED",
    "succeeded": "SUCCEEDED",
    "success": "SUCCEEDED",
    "failed": "FAILED",
    "failure": "FAILED",
    "error": "FAILED",
    "cancelled": "CANCELLED",
    "canceled": "CANCELLED",
}


class CayuEvidenceError(ValueError):
    """La evidencia de Cayu contradice el contrato autorizado por SCC."""


def _plain(value: Any) -> Any:
    """Convierte eventos y modelos a estructuras serializables sin perder datos."""
    if value is None or isinstance(value, (str, int, float, bool)):
        return value

    if isinstance(value, Decimal):
        return str(value)

    if isinstance(value, Mapping):
        return {str(k): _plain(v) for k, v in value.items()}

    model_dump = getattr(value, "model_dump", None)
    if callable(model_dump):
        return _plain(model_dump(mode="json"))

    to_dict = getattr(value, "dict", None)
    if callable(to_dict):
        return _plain(to_dict())

    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]

    if hasattr(value, "__dict__"):
        return _plain(vars(value))

    return {"_unserialized_type": type(value).__qualname__, "_repr": repr(value)}


def _canonical_json(value: Any) -> bytes:
    return json.dumps(
        _plain(value),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def _first(mapping: Mapping[str, Any], names: tuple[str, ...]) -> Any:
    for name in names:
        if name in mapping and mapping[name] is not None:
            return mapping[name]
    return None


def _token_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = int(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return parsed if parsed >= 0 else None


def _normalize_status(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip().lower()
    return _TERMINAL_MAP.get(text)


@dataclass
class CayuExecutionEvidence:
    task_id: str
    operation_id: str
    contract_digest: str
    runtime_execution_id: str | None
    scc_status: str | None
    result: Any
    usage: dict[str, int | None]
    cost: Any
    events: list[Any]
    evidence_digest: str
    identity_verified: bool
    terminal_verified: bool
    result_present: bool
    usage_present: bool

    @property
    def complete(self) -> bool:
        return (
            self.identity_verified
            and self.terminal_verified
            and self.result_present
            and self.usage_present
            and bool(self.evidence_digest)
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "operation_id": self.operation_id,
            "runtime_execution_id": self.runtime_execution_id,
            "scc_status": self.scc_status,
            "contract_digest": self.contract_digest,
            "result": _plain(self.result),
            "usage": dict(self.usage),
            "cost": _plain(self.cost),
            "events": _plain(self.events),
            "evidence_digest": self.evidence_digest,
            "identity_verified": self.identity_verified,
            "terminal_verified": self.terminal_verified,
            "result_present": self.result_present,
            "usage_present": self.usage_present,
            "complete": self.complete,
        }


@dataclass
class CayuEventAccumulator:
    """
    Acumula eventos de una ejecución Cayu bajo un contrato autorizado por SCC.

    No persiste datos ni ejecuta tareas. La persistencia corresponde al store
    nativo de Cayu y la verificación criptográfica final al verificador de SCC.
    """

    task_id: str
    operation_id: str
    contract_digest: str
    runtime_execution_id: str | None = None
    events: list[Any] = field(default_factory=list)
    status: str | None = None
    result: Any = None
    result_present: bool = False
    usage: dict[str, int | None] = field(
        default_factory=lambda: {
            "input_tokens": None,
            "output_tokens": None,
            "total_tokens": None,
        }
    )
    usage_present: bool = False
    cost: Any = None
    identity_verified: bool = True

    def __post_init__(self) -> None:
        if not self.task_id or not self.operation_id or not self.contract_digest:
            raise CayuEvidenceError(
                "task_id, operation_id y contract_digest son obligatorios"
            )

    def ingest(self, event: Any) -> None:
        item = _plain(event)
        if not isinstance(item, Mapping):
            item = {"value": item}

        item = dict(item)
        self.events.append(item)

        payload = item.get("payload")
        payload_map = payload if isinstance(payload, Mapping) else {}

        event_task_id = _first(item, ("task_id",))
        event_operation_id = _first(item, ("operation_id",))
        event_execution_id = _first(
            item, ("runtime_execution_id", "execution_id")
        )

        if event_task_id is not None and str(event_task_id) != self.task_id:
            self.identity_verified = False
            raise CayuEvidenceError("El evento pertenece a otro task_id")

        if (
            event_operation_id is not None
            and str(event_operation_id) != self.operation_id
        ):
            self.identity_verified = False
            raise CayuEvidenceError("El evento pertenece a otro operation_id")

        if event_execution_id is not None:
            event_execution_id = str(event_execution_id)
            if self.runtime_execution_id is None:
                self.runtime_execution_id = event_execution_id
            elif event_execution_id != self.runtime_execution_id:
                self.identity_verified = False
                raise CayuEvidenceError(
                    "La ejecución cambió de runtime_execution_id"
                )

        status = _normalize_status(
            _first(item, ("scc_status", "status"))
        )
        if status is None:
            status = _normalize_status(payload_map.get("task_status"))
        if status is not None:
            self.status = status

        result = _first(
            item,
            ("final_result", "result", "final_output", "output"),
        )
        if result is None:
            result = _first(
                payload_map,
                ("final_result", "result", "final_output", "output"),
            )
        if result is not None:
            self.result = result
            self.result_present = True

        usage = item.get("usage")
        if usage is None:
            usage = payload_map.get("usage")
        if usage is None:
            usage = payload_map.get("usage_metrics")
        if isinstance(usage, Mapping):
            input_tokens = _token_int(
                _first(usage, ("input_tokens", "prompt_tokens"))
            )
            output_tokens = _token_int(
                _first(usage, ("output_tokens", "completion_tokens"))
            )
            total_tokens = _token_int(
                _first(usage, ("total_tokens",))
            )

            if (
                input_tokens is not None
                or output_tokens is not None
                or total_tokens is not None
            ):
                self.usage = {
                    "input_tokens": input_tokens,
                    "output_tokens": output_tokens,
                    "total_tokens": total_tokens,
                }
                if (
                    self.usage["total_tokens"] is None
                    and input_tokens is not None
                    and output_tokens is not None
                ):
                    self.usage["total_tokens"] = (
                        input_tokens + output_tokens
                    )
                self.usage_present = True

        if "cost" in item and item["cost"] is not None:
            self.cost = item["cost"]

    def finalize(self) -> CayuExecutionEvidence:
        digest_payload = {
            "task_id": self.task_id,
            "operation_id": self.operation_id,
            "runtime_execution_id": self.runtime_execution_id,
            "contract_digest": self.contract_digest,
            "events": self.events,
        }
        digest = sha256(_canonical_json(digest_payload)).hexdigest()

        return CayuExecutionEvidence(
            task_id=self.task_id,
            operation_id=self.operation_id,
            contract_digest=self.contract_digest,
            runtime_execution_id=self.runtime_execution_id,
            scc_status=self.status,
            result=self.result,
            usage=dict(self.usage),
            cost=self.cost,
            events=list(self.events),
            evidence_digest=digest,
            identity_verified=self.identity_verified,
            terminal_verified=self.status in TERMINAL_STATUSES,
            result_present=self.result_present,
            usage_present=self.usage_present,
        )
