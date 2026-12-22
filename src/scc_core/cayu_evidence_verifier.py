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
from .project_context_snapshot import verify_snapshot_digest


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


def verify_cayu_opportunity_evidence(
    raw: dict[str, Any],
    context: Any,
    *,
    request: Any,
    artifact_reader: Callable[[str, str], dict[str, Any]],
    governance: Any | None = None,
) -> VerifiedExecutionEvidence:
    """Verify a CAYU opportunity task, its published bytes and measured usage.

    SCC's persisted OperationRequest and TrustedOperationContext are the
    authority. Runtime-reported identity is compared with them, never used to
    construct them.
    """
    if not isinstance(raw, dict):
        raise CayuEvidenceError("raw inspection must be a dict")
    runtime_id = getattr(context, "runtime_execution_id", None)
    identity = {
        "operation_id": getattr(context, "operation_id", None),
        "project_id": getattr(context, "project_id", None),
        "task_id": getattr(context, "task_id", None),
        "actor_id": getattr(context, "actor_id", None),
        "action": getattr(context, "action", None),
        "payload_digest": getattr(context, "payload_digest", None),
    }
    if not isinstance(runtime_id, str) or not runtime_id.strip():
        raise CayuEvidenceError("trusted runtime_execution_id is missing")
    if any(not isinstance(value, str) or not value.strip() for value in identity.values()):
        raise CayuEvidenceError("trusted SCC operation identity is incomplete")
    if identity["action"] != "opportunity.evaluate":
        raise CayuEvidenceError("trusted SCC action is not opportunity.evaluate")
    if (
        getattr(request, "operation_id", None) != identity["operation_id"]
        or getattr(request, "project_id", None) != identity["project_id"]
        or getattr(request, "task_id", None) != identity["task_id"]
        or getattr(request, "actor_id", None) != identity["actor_id"]
        or getattr(request, "action", None) != identity["action"]
        or getattr(request, "payload_digest", None) != identity["payload_digest"]
    ):
        raise CayuEvidenceError("persisted SCC request does not match trusted operation context")
    request_payload = getattr(request, "payload", None)
    if not isinstance(request_payload, dict):
        raise CayuEvidenceError("persisted SCC opportunity payload is missing")
    if (
        request_payload.get("project_id") != identity["project_id"]
        or request_payload.get("scc_task_id") != identity["task_id"]
    ):
        raise CayuEvidenceError("persisted SCC payload project/task identity mismatch")

    def request_text(field: str) -> str:
        value = request_payload.get(field)
        if not isinstance(value, str) or not value.strip():
            raise CayuEvidenceError(f"persisted SCC payload is missing {field}")
        return value.strip()

    if (
        request_text("authorization_id") != request_text("authorization_ref")
        or request_text("execution_principal") != identity["actor_id"]
    ):
        raise CayuEvidenceError("persisted SCC authorization identity is inconsistent")
    from .execution_governance import opportunity_request_digest
    approved_digest = opportunity_request_digest(
        project_id=identity["project_id"],
        plan_id=request_text("plan_id"),
        scc_task_id=identity["task_id"],
        request_id=request_text("request_id"),
        idea=request_text("idea"),
        context=request_payload.get("context"),
    )
    if request_text("request_digest") != approved_digest:
        raise CayuEvidenceError("persisted SCC approved-request digest does not match its canonical content")
    snapshot = request_payload.get("project_context_snapshot")
    snapshot_identity = None
    if snapshot is not None:
        if not isinstance(snapshot, dict) or not verify_snapshot_digest(snapshot):
            raise CayuEvidenceError("persisted Project Context Snapshot is invalid or has a digest mismatch")
        if (
            snapshot.get("contract") != "scc.project_context_snapshot"
            or snapshot.get("contract_version") != "1.0"
        ):
            raise CayuEvidenceError("unsupported Project Context Snapshot contract")
        snapshot_project = snapshot.get("project")
        snapshot_request = snapshot.get("request")
        if not isinstance(snapshot_project, dict) or not isinstance(snapshot_request, dict):
            raise CayuEvidenceError("Project Context Snapshot omitted project or request identity")
        if (
            snapshot_project.get("project_id") != identity["project_id"]
            or snapshot_project.get("plan_id") != request_text("plan_id")
            or snapshot_request.get("project_id") != identity["project_id"]
            or snapshot_request.get("task_id") != identity["task_id"]
            or snapshot_request.get("principal_id") != identity["actor_id"]
            or snapshot_request.get("action") != identity["action"]
            or snapshot_request.get("request_id") != request_text("request_id")
            or snapshot_request.get("baseline_approval_ref") != request_text("baseline_approval_ref")
            or not request_text("authorization_ref")
            or snapshot_request.get("idempotency_key") != request_text("idempotency_key")
        ):
            raise CayuEvidenceError("Project Context Snapshot does not match persisted SCC operation request")
        try:
            from datetime import datetime, timezone
            expires = datetime.fromisoformat(snapshot["expires_at"].replace("Z", "+00:00"))
            if expires.tzinfo is None or expires.utcoffset() is None:
                raise ValueError("snapshot expiry requires timezone")
            if expires <= datetime.now(timezone.utc):
                raise ValueError("snapshot expired")
        except (KeyError, TypeError, ValueError):
            raise CayuEvidenceError("Project Context Snapshot is expired or has invalid expiry") from None
        snapshot_identity = {
            "snapshot_id": snapshot.get("snapshot_id"),
            "snapshot_digest": snapshot.get("snapshot_digest"),
            "contract_version": snapshot.get("contract_version"),
        }
        if any(not isinstance(value, str) or not value for value in snapshot_identity.values()):
            raise CayuEvidenceError("Project Context Snapshot identity is incomplete")

    if (
        raw.get("id") != runtime_id
        or raw.get("runtime_execution_id") != runtime_id
        or raw.get("task_type") != "scc.opportunity.evaluate"
        or raw.get("status") != "completed"
        or raw.get("scc_status") != "SUCCEEDED"
    ):
        raise CayuEvidenceError("CAYU terminal task identity or status is invalid")
    scc = raw.get("scc")
    if not isinstance(scc, dict) or any(scc.get(key) != value for key, value in identity.items()):
        raise CayuEvidenceError("CAYU SCC envelope does not match trusted SCC identity")

    result = raw.get("result")
    if not isinstance(result, dict):
        raise CayuEvidenceError("CAYU task result is missing")
    if (
        result.get("status") != "READY_FOR_SCC_REVIEW"
        or result.get("operation_id") != identity["operation_id"]
        or result.get("project_id") != identity["project_id"]
        or result.get("task_id") != identity["task_id"]
        or result.get("runtime_execution_id") != runtime_id
        or result.get("actor_id") != identity["actor_id"]
    ):
        raise CayuEvidenceError("CAYU task result does not match trusted SCC identity")

    receipt = result.get("receipt")
    usage = result.get("usage")
    if not isinstance(receipt, dict) or not isinstance(usage, dict):
        raise CayuEvidenceError("CAYU result omitted its receipt or usage evidence")
    if snapshot_identity is not None:
        for field, expected in snapshot_identity.items():
            if result.get(field) != expected or receipt.get(field) != expected:
                raise CayuEvidenceError(f"CAYU receipt Project Context Snapshot mismatch: {field}")
    for field, expected in (
        ("authorization_id", request_text("authorization_id")),
        ("approved_by", request_text("approved_by")),
        ("execution_principal", request_text("execution_principal")),
        ("dispatch_intent_ref", request_text("dispatch_intent_ref")),
        ("request_digest", request_text("request_digest")),
        ("snapshot_id", snapshot_identity["snapshot_id"] if snapshot_identity else None),
        ("snapshot_digest", snapshot_identity["snapshot_digest"] if snapshot_identity else None),
        ("contract_version", snapshot_identity["contract_version"] if snapshot_identity else None),
    ):
        if expected is not None and (result.get(field) != expected or receipt.get(field) != expected):
            raise CayuEvidenceError(f"CAYU result/receipt governance correlation mismatch: {field}")
    for field, expected in (
        ("project_id", identity["project_id"]),
        ("plan_id", request_text("plan_id")),
        ("scc_task_id", identity["task_id"]),
        ("request_id", request_text("request_id")),
        ("authorization_ref", request_text("authorization_ref")),
        ("task_id", runtime_id),
    ):
        if receipt.get(field) != expected:
            raise CayuEvidenceError(f"CAYU receipt identity mismatch: {field}")
    # Independently reconcile the CAYU receipt against SCC's durable authorization
    # and dispatch-intent records, not merely against values echoed by the runtime.
    if governance is None:
        raise CayuEvidenceError("SCC durable governance reader is required for opportunity receipt verification")
    authorization = governance.get_authorization(request_text("authorization_id"))
    intent = governance.get_intent(request_text("dispatch_intent_ref"))
    if (
        authorization.authorization_id != request_text("authorization_id")
        or authorization.approved_by != request_text("approved_by")
        or authorization.principal_id != request_text("execution_principal")
        or authorization.request_digest != request_text("request_digest")
        or authorization.project_id != identity["project_id"]
        or authorization.plan_id != request_text("plan_id")
        or authorization.task_id != identity["task_id"]
        or intent.authorization_id != authorization.authorization_id
        or intent.request_digest != authorization.request_digest
        or intent.runtime_name != "cayu"
        or intent.runtime_execution_id != runtime_id
    ):
        raise CayuEvidenceError("CAYU receipt does not reconcile to SCC authorization and dispatch intent")

    if (
        receipt.get("receipt_contract") != "scc.opportunity.dossier.receipt.v1"
        or receipt.get("readback_verified") is not True
        or receipt.get("verification_status") != "VERIFIED"
        or receipt.get("delivery_status") != "PUBLISHED"
        or receipt.get("human_decision_required") is not True
        or receipt.get("funding_authorized") is not False
        or receipt.get("external_side_effects_allowed") is not False
    ):
        raise CayuEvidenceError("CAYU receipt violates the SCC governance boundary")
    if receipt.get("usage") != usage:
        raise CayuEvidenceError("task usage and receipt usage disagree")

    expected_steps = {"strategic", "technical", "financial", "red_team", "integrator"}
    if (
        usage.get("contract") != "cayu.model-usage.v1"
        or usage.get("measurement_status") != "MEASURED"
        or not isinstance(usage.get("steps"), dict)
        or set(usage["steps"]) != expected_steps
    ):
        raise CayuEvidenceError("CAYU model usage is incomplete or unmeasured")
    usage_fields = (
        "input_tokens", "output_tokens", "reasoning_tokens",
        "cached_input_tokens", "total_tokens", "model_calls",
        "unmeasured_model_calls",
    )
    totals = {field: 0 for field in usage_fields}
    for step_name, step_usage in usage["steps"].items():
        if not isinstance(step_usage, dict) or step_usage.get("usage_available") is not True:
            raise CayuEvidenceError(f"model usage is unavailable for {step_name}")
        for field in usage_fields:
            value = step_usage.get(field)
            if type(value) is not int or value < 0:
                raise CayuEvidenceError(f"invalid model usage field {step_name}.{field}")
            totals[field] += value
        if step_usage["model_calls"] < 1 or step_usage["unmeasured_model_calls"] != 0:
            raise CayuEvidenceError(f"model usage is incomplete for {step_name}")
    if any(usage.get(field) != value for field, value in totals.items()):
        raise CayuEvidenceError("aggregate model usage does not match per-step usage")
    if usage["total_tokens"] != usage["input_tokens"] + usage["output_tokens"]:
        raise CayuEvidenceError("aggregate total_tokens does not equal input plus output")
    usage_digest_hex = hashlib.sha256(_canonical_json(usage)).hexdigest()
    if (
        result.get("usage_digest_sha256") != usage_digest_hex
        or receipt.get("usage_digest_sha256") != usage_digest_hex
    ):
        raise CayuEvidenceError("CAYU usage digest mismatch")

    artifact_id = receipt.get("artifact_id")
    if not isinstance(artifact_id, str) or not artifact_id.strip():
        raise CayuEvidenceError("CAYU receipt omitted artifact_id")
    artifact_store_id = receipt.get("artifact_store_id")
    if not isinstance(artifact_store_id, str) or not artifact_store_id.strip():
        raise CayuEvidenceError("CAYU receipt omitted artifact_store_id")
    try:
        artifact = artifact_reader(runtime_id, artifact_id)
    except Exception as exc:
        raise CayuEvidenceError(
            f"CAYU artifact retrieval failed: {type(exc).__name__}"
        ) from exc
    if not isinstance(artifact, dict):
        raise CayuEvidenceError("CAYU artifact reader returned invalid data")
    if (
        artifact.get("runtime_execution_id") != runtime_id
        or artifact.get("artifact_id") != artifact_id
        or any(artifact.get(key) != value for key, value in identity.items())
        or artifact.get("receipt") != receipt
        or artifact.get("artifact_store_id") != artifact_store_id
        or artifact.get("filename") != "opportunity-dossier.json"
    ):
        raise CayuEvidenceError("CAYU artifact response identity mismatch")
    content = artifact.get("content_bytes")
    if not isinstance(content, bytes):
        raise CayuEvidenceError("CAYU artifact response omitted exact content bytes")
    content_digest_hex = hashlib.sha256(content).hexdigest()
    if (
        artifact.get("content_digest_sha256") != content_digest_hex
        or receipt.get("content_digest_sha256") != content_digest_hex
        or artifact.get("dossier_digest_sha256") != receipt.get("dossier_digest_sha256")
        or artifact.get("size_bytes") != len(content)
        or artifact.get("content_type") != "application/json"
    ):
        raise CayuEvidenceError("CAYU artifact content or metadata digest mismatch")
    try:
        dossier = json.loads(content.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise CayuEvidenceError("CAYU dossier artifact is not valid UTF-8 JSON") from None
    if not isinstance(dossier, dict):
        raise CayuEvidenceError("CAYU dossier artifact must be a JSON object")
    dossier_digest = dossier.get("digest_sha256")
    dossier_body = dict(dossier)
    dossier_body.pop("digest_sha256", None)
    dossier_digest_hex = hashlib.sha256(_canonical_json(dossier_body)).hexdigest()
    if (
        dossier_digest != dossier_digest_hex
        or dossier_digest != receipt.get("dossier_digest_sha256")
        or dossier.get("contract") != "scc.opportunity.evaluation.v1"
        or dossier.get("project_id") != identity["project_id"]
        or dossier.get("plan_id") != request_text("plan_id")
        or dossier.get("scc_task_id") != identity["task_id"]
        or dossier.get("request_id") != request_text("request_id")
        or dossier.get("authorization_ref") != request_text("authorization_ref")
        or dossier.get("idea") != request_text("idea")
        or dossier.get("verification_status") != "VERIFIED"
        or dossier.get("human_decision_required") is not True
        or not isinstance(dossier.get("opinions"), dict)
        or set(dossier["opinions"]) != {"strategic", "technical", "financial"}
        or any(not isinstance(item, dict) for item in dossier["opinions"].values())
        or not isinstance(dossier.get("red_team"), dict)
        or not isinstance(dossier.get("integrator"), dict)
        or dossier["integrator"].get("recommendation") not in {"GO", "NO_GO", "PIVOT"}
    ):
        raise CayuEvidenceError("SCC independently verified dossier identity or digest mismatch")
    expected_phases = {
        "1_independent_assessments": "COMPLETED",
        "2_adversarial_review": "COMPLETED",
        "3_integrator_synthesis": "COMPLETED",
        "4_contract_verification": "VERIFIED",
        "5_scc_governance_handoff": "PENDING_SCC_DECISION",
    }
    if dossier.get("phase_status") != expected_phases:
        raise CayuEvidenceError("SCC dossier does not contain all five verified phases")

    evidence_payload = {
        "contract": "scc.cayu.opportunity.evidence.v1",
        **identity,
        "runtime_execution_id": runtime_id,
        "snapshot_id": snapshot_identity["snapshot_id"] if snapshot_identity else None,
        "snapshot_digest": snapshot_identity["snapshot_digest"] if snapshot_identity else None,
        "authorization_id": authorization.authorization_id,
        "approved_by": authorization.approved_by,
        "execution_principal": authorization.principal_id,
        "dispatch_intent_ref": intent.intent_id,
        "authorization_request_digest": authorization.request_digest,
        "artifact_id": artifact_id,
        "content_digest_sha256": content_digest_hex,
        "dossier_digest_sha256": dossier_digest_hex,
        "usage_digest_sha256": usage_digest_hex,
    }
    return VerifiedExecutionEvidence(
        actual_tokens=usage["total_tokens"],
        actual_cost_microunits=None,
        usage_digest="sha256:" + usage_digest_hex,
        evidence_digest=_sha256_prefixed(_canonical_json(evidence_payload)),
    )


def build_cayu_opportunity_evidence_verifier(
    *, store: Any, artifact_reader: Callable[[str, str], dict[str, Any]]
) -> Callable[[dict[str, Any], Any], VerifiedExecutionEvidence]:
    """Bind artifact verification to SCC's persisted OperationRequest."""
    from .execution_governance import ExecutionGovernanceStore
    governance = getattr(store, "governance", None)
    if governance is None:
        database = getattr(store, "database", None)
        if database is None:
            raise CayuEvidenceError("SCC durable governance database is required")
        governance = ExecutionGovernanceStore(database)

    def verify(raw: dict[str, Any], context: Any) -> VerifiedExecutionEvidence:
        operation_id = getattr(context, "operation_id", None)
        if not isinstance(operation_id, str) or not operation_id.strip():
            raise CayuEvidenceError("trusted operation_id is missing")
        try:
            request = store.get_operation_request(operation_id)
        except Exception as exc:
            raise CayuEvidenceError(
                f"SCC persisted OperationRequest is unavailable: {type(exc).__name__}"
            ) from exc
        return verify_cayu_opportunity_evidence(
            raw,
            context,
            request=request,
            artifact_reader=artifact_reader,
            governance=governance,
        )

    return verify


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


__all__ = [
    "build_cayu_opportunity_evidence_verifier",
    "verify_cayu_evidence",
    "verify_cayu_opportunity_evidence",
]
