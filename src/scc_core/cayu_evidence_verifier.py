"""Evidence verifier that bridges Cayu native inspection with SCC authority.

Reconstructs a VerifiedExecutionEvidence from:
  1. The raw dict returned by CayuReconciliationAdapter's runtime.inspect()
  2. The persisted events in cayu_result_store (SQLite)

Fail-closed: never invents usage, cost, or digests. If any required piece
is missing, raises CayuEvidenceError so the reconciliation does not settle.
"""
from __future__ import annotations

import hashlib
import json
from decimal import Decimal, InvalidOperation
from typing import Any, Callable

from .cayu_execution_evidence import (
    CayuEventAccumulator,
    CayuEvidenceError,
    CayuExecutionEvidence,
)
from .cayu_result_store import get_execution as _default_get_execution
from .reconciliation import VerifiedExecutionEvidence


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


def _canonical_json(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def _sha256_prefixed(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def _normalize_status(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip().lower()
    return _TERMINAL_MAP.get(text)


def _contract_digest_from_scc(scc: Any, *, task_id: str, operation_id: str) -> str:
    """Derive contract_digest from the scc block if present, else from task+operation.

    The runtime may return either:
      - raw.scc (the SCC block from the native gateway), or
      - raw.scc_execution (the durable execution view from runtime.py).
    When neither includes the full contract, fall back to a deterministic
    digest of {task_id, operation_id}. This is consistent across runs.
    """
    if isinstance(scc, dict):
        required = ("operation_id", "actor_id", "action", "payload_digest")
        if all(
            isinstance(scc.get(k), str) and scc[k].strip()
            for k in required
        ):
            payload = {
                "task_id": task_id,
                "operation_id": scc["operation_id"],
                "project_id": scc.get("project_id"),
                "actor_id": scc["actor_id"],
                "action": scc["action"],
                "payload_digest": scc["payload_digest"],
            }
            return _sha256_prefixed(_canonical_json(payload))
    # Fallback: minimal deterministic digest
    return _sha256_prefixed(_canonical_json({
        "task_id": task_id,
        "operation_id": operation_id,
        "source": "verifier-fallback",
    }))


def _cost_to_microunits(cost: Any) -> int | None:
    if cost is None:
        return None
    try:
        if isinstance(cost, str):
            value = Decimal(cost)
        elif isinstance(cost, (int, float, Decimal)):
            value = Decimal(str(cost))
        else:
            return None
    except (InvalidOperation, ValueError):
        return None
    if value < 0:
        return None
    micro = value * Decimal("1000000")
    try:
        return int(micro)
    except (ValueError, OverflowError):
        return None


def _reconstruct_evidence(
    raw: dict[str, Any],
    get_execution: Callable[[str], dict[str, Any] | None],
) -> tuple[CayuExecutionEvidence, dict[str, int | None]]:
    if not isinstance(raw, dict):
        raise CayuEvidenceError("raw inspection must be a dict")

    task_id = raw.get("id") or raw.get("task_id")
    if not isinstance(task_id, str) or not task_id.strip():
        raise CayuEvidenceError("raw inspection is missing task_id")

    runtime_execution_id = raw.get("runtime_execution_id") or raw.get("id")
    if not isinstance(runtime_execution_id, str) or not runtime_execution_id.strip():
        raise CayuEvidenceError("raw inspection is missing runtime_execution_id")
    if runtime_execution_id != task_id:
        raise CayuEvidenceError(
            "raw inspection task_id and runtime_execution_id disagree"
        )

    scc = raw.get("scc")
    operation_id = None
    if isinstance(scc, dict):
        operation_id = scc.get("operation_id")
    if not operation_id:
        operation_id = raw.get("operation_id")
    if not isinstance(operation_id, str) or not operation_id.strip():
        raise CayuEvidenceError("raw inspection is missing operation_id")

    contract_digest = _contract_digest_from_scc(
        scc, task_id=task_id, operation_id=operation_id,
    )

    persisted = get_execution(task_id)
    if persisted is None:
        raise CayuEvidenceError(
            "no persisted SCC execution record for task; "
            "the worker must have called save_execution"
        )

    if persisted.get("operation_id") and persisted["operation_id"] != operation_id:
        raise CayuEvidenceError(
            "persisted SCC execution operation_id does not match raw inspection"
        )

    events = persisted.get("events")
    if not isinstance(events, list) or not events:
        raise CayuEvidenceError(
            "persisted SCC execution has no events to verify"
        )

    observed_status = _normalize_status(raw.get("status"))
    if observed_status is None:
        raise CayuEvidenceError(
            "raw inspection status is not a recognized terminal status"
        )

    accumulator = CayuEventAccumulator(
        task_id=task_id,
        operation_id=operation_id,
        contract_digest=contract_digest,
        runtime_execution_id=runtime_execution_id,
    )
    for event in events:
        accumulator.ingest(event)

    raw_result = raw.get("result")
    if raw_result is not None:
        accumulator.ingest({
            "type": "scc.external_result",
            "result": raw_result,
            "source": "inspect_task",
        })

    evidence = accumulator.finalize()

    if evidence.scc_status != observed_status:
        raise CayuEvidenceError(
            "event-derived terminal status disagrees with raw inspection"
        )

    if not evidence.complete:
        missing = [
            name for name, ok in (
                ("identity_verified", evidence.identity_verified),
                ("terminal_verified", evidence.terminal_verified),
                ("result_present", evidence.result_present),
                ("usage_present", evidence.usage_present),
                ("evidence_digest", bool(evidence.evidence_digest)),
            )
            if not ok
        ]
        raise CayuEvidenceError(
            "Cayu execution evidence is incomplete: " + ", ".join(missing)
        )

    usage = dict(evidence.usage)
    if usage.get("total_tokens") is None:
        if (
            usage.get("input_tokens") is not None
            and usage.get("output_tokens") is not None
        ):
            usage["total_tokens"] = (
                usage["input_tokens"] + usage["output_tokens"]
            )

    return evidence, usage


def verify_cayu_evidence(
    raw: dict[str, Any],
    *,
    get_execution: Callable[[str], dict[str, Any] | None] | None = None,
) -> VerifiedExecutionEvidence:
    """Build a VerifiedExecutionEvidence from raw inspection + persisted events.

    The default get_execution reads SCC's own SQLite table
    scc_execution_results via scc_core.cayu_result_store.
    """
    resolver = get_execution or _default_get_execution
    evidence, usage = _reconstruct_evidence(raw, resolver)

    total_tokens = usage.get("total_tokens")
    actual_tokens = None if total_tokens is None else int(total_tokens)
    actual_cost = _cost_to_microunits(evidence.cost)

    usage_digest = _sha256_prefixed(_canonical_json(usage))
    evidence_digest = _sha256_prefixed(
        evidence.evidence_digest.encode("ascii")
    )

    return VerifiedExecutionEvidence(
        actual_tokens=actual_tokens,
        actual_cost_microunits=actual_cost,
        usage_digest=usage_digest,
        evidence_digest=evidence_digest,
    )


__all__ = ["verify_cayu_evidence"]
