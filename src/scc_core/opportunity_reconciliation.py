"""SCC-owned reconciliation of CAYU opportunity tasks and published evidence."""
from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from typing import Any, Mapping

from .errors import AuthorizationError, ConflictError, ValidationError
from .execution_governance import DispatchIntent, ExecutionAuthorization, ExecutionGovernanceStore
from .budget_ledger import BudgetLedger
from .reconciliation import ReconciliationResult, VerifiedExecutionEvidence
from .project_context_snapshot import canonical_json, verify_snapshot_digest
from .project_context_snapshot_store import ProjectContextSnapshotStore
from .store import SQLiteStore


_TERMINAL = {"SUCCEEDED", "FAILED", "CANCELLED"}
_PHASES = {
    "1_independent_assessments": "COMPLETED",
    "2_adversarial_review": "COMPLETED",
    "3_integrator_synthesis": "COMPLETED",
    "4_contract_verification": "VERIFIED",
    "5_scc_governance_handoff": "PENDING_SCC_DECISION",
}
_ROLES = {"strategic", "technical", "financial", "red_team", "integrator"}
_USAGE_FIELDS = (
    "input_tokens", "output_tokens", "reasoning_tokens",
    "cached_input_tokens", "total_tokens", "model_calls",
    "unmeasured_model_calls",
)


def _canonical_bytes(value: Any) -> bytes:
    try:
        return json.dumps(
            value, ensure_ascii=False, sort_keys=True,
            separators=(",", ":"), allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError):
        raise ValidationError("Evidence contains non-canonical JSON data") from None


def _sha256(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _required_text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValidationError(f"Evidence field {field} is missing")
    return value


def _verify_usage(usage: Any) -> int:
    if not isinstance(usage, dict):
        raise ValidationError("CAYU model usage evidence is missing")
    if usage.get("contract") != "cayu.model-usage.v1" or usage.get("measurement_status") != "MEASURED":
        raise ValidationError("CAYU model usage is not fully measured")
    steps = usage.get("steps")
    if not isinstance(steps, dict) or set(steps) != _ROLES:
        raise ValidationError("CAYU usage must cover exactly five model sessions")
    totals = {field: 0 for field in _USAGE_FIELDS}
    for role, row in steps.items():
        if not isinstance(row, dict) or row.get("usage_available") is not True:
            raise ValidationError(f"CAYU usage is unavailable for {role}")
        for field in _USAGE_FIELDS:
            value = row.get(field)
            if type(value) is not int or value < 0:
                raise ValidationError(f"CAYU usage counter {role}.{field} is invalid")
            totals[field] += value
        if row["model_calls"] < 1 or row["unmeasured_model_calls"] != 0:
            raise ValidationError(f"CAYU usage for {role} contains unmeasured model calls")
        if row["total_tokens"] != row["input_tokens"] + row["output_tokens"]:
            raise ValidationError(f"CAYU usage total does not reconcile for {role}")
    for field, expected in totals.items():
        if type(usage.get(field)) is not int or usage[field] != expected:
            raise ValidationError(f"CAYU aggregate usage does not reconcile: {field}")
    if usage["total_tokens"] != usage["input_tokens"] + usage["output_tokens"]:
        raise ValidationError("CAYU aggregate total_tokens does not reconcile")
    return usage["total_tokens"]


def _verify_dossier_structure(dossier: dict[str, Any]) -> None:
    """Independently recompute all five-phase dossier component digests and gates."""
    agents = {
        "strategic": "opc.strategy",
        "technical": "sdlc.technical_feasibility",
        "financial": "sdlc.financial_feasibility",
    }

    def text_field(value: Any, field: str) -> str:
        return _required_text(value, field).strip()

    def string_list(value: Any, field: str) -> list[str]:
        if not isinstance(value, list) or any(
            not isinstance(item, str) or not item.strip() for item in value
        ):
            raise ValidationError(f"Dossier {field} must be a list of non-empty strings")
        return [item.strip() for item in value]

    def evidence_list(value: Any, field: str) -> None:
        if not isinstance(value, list):
            raise ValidationError(f"Dossier {field} must be an evidence list")
        for index, item in enumerate(value):
            if not isinstance(item, dict):
                raise ValidationError(f"Dossier {field}[{index}] must be an object")
            text_field(item.get("claim"), f"{field}[{index}].claim")
            text_field(item.get("source_ref"), f"{field}[{index}].source_ref")

    opinions = dossier.get("opinions")
    if not isinstance(opinions, dict) or set(opinions) != set(agents):
        raise ValidationError("Dossier must contain exactly three independent opinions")
    for role, expected_agent in agents.items():
        opinion = opinions[role]
        if not isinstance(opinion, dict) or opinion.get("agent_id") != expected_agent:
            raise ValidationError(f"Dossier {role} agent attribution mismatch")
        record = dict(opinion)
        digest = record.pop("digest_sha256", None)
        if not isinstance(digest, str) or digest != _sha256(_canonical_bytes(record)):
            raise ValidationError(f"Dossier {role} opinion digest mismatch")
        if record.get("position") not in {"SUPPORT", "CONDITIONAL", "OPPOSE", "INSUFFICIENT_EVIDENCE"}:
            raise ValidationError(f"Dossier {role} position is invalid")
        text_field(record.get("summary"), f"{role}.summary")
        evidence_list(record.get("evidence"), f"{role}.evidence")
        string_list(record.get("assumptions"), f"{role}.assumptions")
        string_list(record.get("risks"), f"{role}.risks")
        string_list(record.get("questions"), f"{role}.questions")
        text_field(record.get("session_ref"), f"{role}.session_ref")
        confidence = record.get("confidence")
        if confidence is not None and (
            isinstance(confidence, bool)
            or not isinstance(confidence, (int, float))
            or not 0 <= confidence <= 1
        ):
            raise ValidationError(f"Dossier {role} confidence is invalid")

    red = dossier.get("red_team")
    if not isinstance(red, dict) or red.get("agent_id") != "sdlc.red_team":
        raise ValidationError("Dossier Red Team attribution is invalid")
    red_record = dict(red)
    red_digest = red_record.pop("digest_sha256", None)
    if not isinstance(red_digest, str) or red_digest != _sha256(_canonical_bytes(red_record)):
        raise ValidationError("Dossier Red Team digest mismatch")
    text_field(red_record.get("session_ref"), "red_team.session_ref")
    text_field(red_record.get("summary"), "red_team.summary")
    string_list(red_record.get("objections"), "red_team.objections")
    red_questions = string_list(red_record.get("unresolved_questions"), "red_team.unresolved_questions")
    red_risks = string_list(red_record.get("risks"), "red_team.risks")
    affected = string_list(red_record.get("affected_opinions"), "red_team.affected_opinions")
    if any(role not in agents for role in affected):
        raise ValidationError("Dossier Red Team references an unknown opinion")

    integrator = dossier.get("integrator")
    if not isinstance(integrator, dict) or integrator.get("agent_id") != "sdlc.committee_moderator":
        raise ValidationError("Dossier integrator attribution is invalid")
    integrator_record = dict(integrator)
    integrator_digest = integrator_record.pop("digest_sha256", None)
    if not isinstance(integrator_digest, str) or integrator_digest != _sha256(_canonical_bytes(integrator_record)):
        raise ValidationError("Dossier integrator digest mismatch")
    text_field(integrator_record.get("session_ref"), "integrator.session_ref")
    text_field(integrator_record.get("executive_summary"), "integrator.executive_summary")
    recommendation = integrator_record.get("recommendation")
    if recommendation not in {"GO", "NO_GO", "PIVOT"}:
        raise ValidationError("Dossier integrator recommendation is invalid")
    evidence_list(integrator_record.get("evidence"), "integrator.evidence")
    string_list(integrator_record.get("assumptions"), "integrator.assumptions")
    risks = string_list(integrator_record.get("risks"), "integrator.risks")
    questions = string_list(integrator_record.get("unresolved_questions"), "integrator.unresolved_questions")
    expected_opinion_digests = {
        role: opinions[role]["digest_sha256"] for role in agents
    }
    if integrator_record.get("opinion_digests") != expected_opinion_digests:
        raise ValidationError("Dossier integrator opinion references mismatch")
    if integrator_record.get("red_team_digest") != red_digest:
        raise ValidationError("Dossier integrator Red Team reference mismatch")
    if not set(red_questions).issubset(set(questions)) or not set(red_risks).issubset(set(risks)):
        raise ValidationError("Dossier integrator omitted Red Team findings")
    if recommendation == "GO" and (
        not integrator_record["evidence"]
        or questions
        or any(opinions[role]["position"] != "SUPPORT" for role in agents)
    ):
        raise ValidationError("Dossier GO recommendation violates deterministic acceptance gate")

def verify_cayu_opportunity_evidence(
    raw: dict[str, Any],
    *,
    authorization: ExecutionAuthorization,
    intent: DispatchIntent,
    snapshot: dict[str, Any],
    artifact_reader,
) -> VerifiedExecutionEvidence:
    """Verify the exact task, receipt, five-phase dossier, artifact bytes and usage."""
    if not isinstance(raw, dict):
        raise ValidationError("CAYU task inspection must be an object")
    if not isinstance(snapshot, dict) or not verify_snapshot_digest(snapshot):
        raise ValidationError("Persisted Project Context Snapshot is invalid")
    snapshot_id = _required_text(snapshot.get("snapshot_id"), "snapshot_id")
    snapshot_digest = _required_text(snapshot.get("snapshot_digest"), "snapshot_digest")
    snapshot_project = snapshot.get("project")
    if not isinstance(snapshot_project, dict) or snapshot_project.get("project_id") != intent.project_id:
        raise ConflictError("Persisted Snapshot project does not match dispatch intent")
    runtime_id = _required_text(intent.runtime_execution_id, "runtime_execution_id")
    if intent.runtime_name != "cayu" or raw.get("id") != runtime_id:
        raise ConflictError("CAYU task identity does not match SCC dispatch intent")
    if raw.get("task_type") != "scc.opportunity.evaluate" or raw.get("status") != "completed":
        raise ValidationError("CAYU opportunity task is not successfully completed")

    task_input = raw.get("input")
    task_metadata = raw.get("metadata")
    result = raw.get("result")
    if not isinstance(task_input, dict) or not isinstance(task_metadata, dict) or not isinstance(result, dict):
        raise ValidationError("CAYU task input, metadata or result is missing")

    request_id = _required_text(task_input.get("request_id"), "request_id")
    idea = _required_text(task_input.get("idea"), "idea")
    context = task_input.get("context", {})
    if not isinstance(context, dict):
        raise ValidationError("CAYU opportunity context must be an object")
    expected = {
        "project_id": intent.project_id,
        "plan_id": intent.plan_id,
        "scc_task_id": intent.task_id,
        "request_digest": intent.request_digest,
        "authorization_ref": authorization.authorization_id,
        "dispatch_intent_ref": intent.intent_id,
    }
    for field, value in expected.items():
        if task_input.get(field) != value:
            raise ConflictError(f"CAYU task input does not match SCC intent: {field}")
    if context.get("snapshot_id") != snapshot_id or context.get("snapshot_digest") != snapshot_digest:
        raise ConflictError("CAYU task context does not match the persisted Snapshot")
    if (
        task_metadata.get("scc_dispatch_intent_id") != intent.intent_id
        or task_metadata.get("scc_authorization_id") != authorization.authorization_id
        or task_metadata.get("scc_request_digest") != intent.request_digest
    ):
        raise ConflictError("CAYU task metadata does not match SCC intent")

    result_expected = {
        "status": "READY_FOR_SCC_REVIEW",
        "workflow": "scc-opportunity-evaluation-five-phase",
        "workflow_status": "COMPLETED",
        "authorization_id": authorization.authorization_id,
        "dispatch_intent_id": intent.intent_id,
        "runtime_execution_id": runtime_id,
        "project_id": intent.project_id,
        "plan_id": intent.plan_id,
        "scc_task_id": intent.task_id,
        "request_digest": intent.request_digest,
        "policy_version": authorization.policy_version,
        "task_id": runtime_id,
        "human_decision_required": True,
        "snapshot_id": snapshot_id,
        "snapshot_digest": snapshot_digest,
    }
    for field, value in result_expected.items():
        if result.get(field) != value:
            raise ConflictError(f"CAYU task result does not match SCC authority: {field}")

    receipt = result.get("receipt")
    if not isinstance(receipt, dict):
        raise ValidationError("CAYU task result omitted its publication receipt")
    receipt_expected = {
        "receipt_contract": "scc.opportunity.dossier.receipt.v1",
        "project_id": intent.project_id,
        "plan_id": intent.plan_id,
        "scc_task_id": intent.task_id,
        "request_id": request_id,
        "authorization_ref": authorization.authorization_id,
        "snapshot_id": snapshot_id,
        "snapshot_digest": snapshot_digest,
        "task_id": runtime_id,
        "artifact_id": result.get("artifact_id"),
        "artifact_store_id": result.get("artifact_store_id"),
        "dossier_digest_sha256": result.get("dossier_digest"),
        "snapshot_id": snapshot_id,
        "snapshot_digest": snapshot_digest,
        "readback_verified": True,
        "verification_status": "VERIFIED",
        "delivery_status": "PUBLISHED",
        "human_decision_required": True,
        "funding_authorized": False,
        "external_side_effects_allowed": False,
    }
    for field, value in receipt_expected.items():
        if receipt.get(field) != value:
            raise ConflictError(f"CAYU publication receipt does not match SCC authority: {field}")

    actual_tokens = _verify_usage(result.get("usage"))
    usage_digest_hex = _sha256(_canonical_bytes(result["usage"]))

    artifact_id = _required_text(receipt.get("artifact_id"), "artifact_id")
    artifact = artifact_reader(runtime_id, artifact_id)
    if not isinstance(artifact, dict):
        raise ValidationError("CAYU artifact readback must be an object")
    content = artifact.get("content_bytes")
    if type(content) is not bytes:
        raise ValidationError("CAYU artifact readback omitted exact bytes")
    content_digest = _sha256(content)
    if receipt.get("content_digest_sha256") != content_digest:
        raise ConflictError("CAYU artifact bytes do not match the publication receipt")
    for field, value in {
        "runtime_execution_id": runtime_id,
        "artifact_id": artifact_id,
        "artifact_store_id": receipt["artifact_store_id"],
        "filename": "opportunity-dossier.json",
        "content_type": "application/json",
        "size_bytes": len(content),
        "content_digest_sha256": content_digest,
        "dossier_digest_sha256": receipt["dossier_digest_sha256"],
        "snapshot_id": snapshot_id,
        "snapshot_digest": snapshot_digest,
        "receipt": receipt,
    }.items():
        if artifact.get(field) != value:
            raise ConflictError(f"CAYU artifact metadata mismatch: {field}")

    try:
        dossier = json.loads(content.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise ValidationError("CAYU dossier artifact is not valid UTF-8 JSON") from None
    if not isinstance(dossier, dict):
        raise ValidationError("CAYU dossier artifact must be a JSON object")
    dossier_body = dict(dossier)
    dossier_digest = dossier_body.pop("digest_sha256", None)
    if not isinstance(dossier_digest, str) or dossier_digest != _sha256(_canonical_bytes(dossier_body)):
        raise ValidationError("CAYU dossier digest verification failed")
    dossier_expected = {
        "contract": "scc.opportunity.evaluation.v1",
        "project_id": intent.project_id,
        "plan_id": intent.plan_id,
        "scc_task_id": intent.task_id,
        "request_id": task_input.get("request_id"),
        "authorization_ref": authorization.authorization_id,
        "snapshot_id": snapshot_id,
        "snapshot_digest": snapshot_digest,
        "idea": idea,
        "verification_status": "VERIFIED",
        "human_decision_required": True,
        "phase_status": _PHASES,
    }
    for field, value in dossier_expected.items():
        if dossier.get(field) != value:
            raise ConflictError(f"CAYU dossier identity or phase mismatch: {field}")
    if dossier_digest != receipt["dossier_digest_sha256"]:
        raise ConflictError("CAYU dossier digest does not match its publication receipt")
    _verify_dossier_structure(dossier)

    evidence_payload = {
        "contract": "scc.cayu.opportunity.evidence.v1",
        "authorization_id": authorization.authorization_id,
        "intent_id": intent.intent_id,
        "project_id": intent.project_id,
        "plan_id": intent.plan_id,
        "scc_task_id": intent.task_id,
        "runtime_execution_id": runtime_id,
        "request_digest": intent.request_digest,
        "snapshot_id": snapshot_id,
        "snapshot_digest": snapshot_digest,
        "artifact_id": artifact_id,
        "content_digest_sha256": content_digest,
        "dossier_digest_sha256": dossier_digest,
        "usage_digest_sha256": usage_digest_hex,
    }
    return VerifiedExecutionEvidence(
        actual_tokens=actual_tokens,
        actual_cost_microunits=None,
        usage_digest="sha256:" + usage_digest_hex,
        evidence_digest="sha256:" + _sha256(_canonical_bytes(evidence_payload)),
    )



class PersistedSnapshotResolver:
    """Resolve the immutable Snapshot from the exact persisted operation linked to an intent."""

    def __init__(self, database: str) -> None:
        self.database = str(database)
        self.operation_store = SQLiteStore(self.database)
        self.snapshot_store = ProjectContextSnapshotStore(self.database)

    def __call__(self, intent: DispatchIntent) -> dict[str, Any]:
        with closing(sqlite3.connect(self.database, timeout=10.0)) as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                "SELECT operation_id,project_id FROM dispatch_operation_links WHERE intent_id=?",
                (intent.intent_id,),
            ).fetchone()
        if row is None or row["project_id"] != intent.project_id:
            raise ConflictError("Dispatch intent has no matching durable OperationRequest link")
        request = self.operation_store.get_operation_request(row["operation_id"])
        if (
            request.project_id != intent.project_id
            or request.task_id != intent.task_id
            or request.action != "opportunity.evaluate"
            or request.payload.get("authorization_id") != intent.authorization_id
            or request.payload.get("dispatch_intent_ref") != intent.intent_id
        ):
            raise ConflictError("Persisted OperationRequest identity does not match dispatch intent")
        embedded = request.payload.get("project_context_snapshot")
        if not isinstance(embedded, dict) or not verify_snapshot_digest(embedded):
            raise ValidationError("Persisted OperationRequest omitted a valid Project Context Snapshot")
        snapshot_id = _required_text(embedded.get("snapshot_id"), "snapshot_id")
        snapshot = self.snapshot_store.get(
            snapshot_id=snapshot_id,
            project_id=intent.project_id,
            principal_id=request.actor_id,
        )
        if canonical_json(embedded) != canonical_json(snapshot):
            raise ConflictError("OperationRequest Snapshot differs from the immutable stored Snapshot")
        context = request.payload.get("context")
        if (
            not isinstance(context, dict)
            or context.get("snapshot_id") != snapshot_id
            or context.get("snapshot_digest") != snapshot["snapshot_digest"]
            or snapshot["request"].get("principal_id") != request.actor_id
            or snapshot["request"].get("task_id") != intent.task_id
            or snapshot["project"].get("plan_id") != intent.plan_id
            or snapshot["request"].get("idempotency_key") != request.idempotency_key
        ):
            raise ConflictError("Persisted OperationRequest context does not bind the exact Snapshot")
        return snapshot


class SCCOpportunityReconciliationAdapter:
    """Reconcile one CAYU opportunity against SCC authority and budget ledgers."""

    _STATUS = {
        "completed": "SUCCEEDED",
        "failed": "FAILED",
        "cancelled": "CANCELLED",
    }

    def __init__(
        self,
        *,
        runtime,
        governance: ExecutionGovernanceStore,
        budget: BudgetLedger,
        worker_id: str,
        lease_seconds: int = 60,
        snapshot_resolver,
    ) -> None:
        if not isinstance(worker_id, str) or not worker_id.strip():
            raise ValidationError("reconciliation worker_id is required")
        if not 1 <= lease_seconds <= 3600:
            raise ValidationError("reconciliation lease_seconds must be between 1 and 3600")
        self.runtime = runtime
        self.governance = governance
        self.budget = budget
        self.worker_id = worker_id
        if not callable(snapshot_resolver):
            raise ValidationError("snapshot_resolver is required for governed reconciliation")
        self.snapshot_resolver = snapshot_resolver
        self.lease_seconds = lease_seconds

    def reconcile(self, intent_id: str) -> ReconciliationResult:
        before = self.governance.get_intent(intent_id)
        if before.runtime_name != "cayu" or not before.runtime_execution_id:
            raise ConflictError("SCC intent has no persisted CAYU runtime identity")
        claim = self.governance.claim_reconciliation(
            intent_id, worker_id=self.worker_id, lease_seconds=self.lease_seconds
        )
        runtime_id = claim.runtime_execution_id
        raw = self.runtime.inspect_task(runtime_id)
        if not isinstance(raw, dict) or raw.get("id") != runtime_id:
            raise ConflictError("CAYU inspection identity does not match SCC intent")
        observed = self._STATUS.get(raw.get("status"))
        if observed not in _TERMINAL:
            return ReconciliationResult(
                "DEFERRED", intent_id, "cayu", runtime_id,
                observed or "UNKNOWN",
            )

        # The reservation becomes UNKNOWN only after CAYU reports a terminal
        # execution. It remains held until all task, dossier, artifact and usage
        # evidence has been independently verified.
        self.budget.mark_unknown(
            intent_id, reason="CAYU terminal execution awaits SCC evidence verification"
        )
        authorization = self.governance.get_authorization(claim.authorization_id)
        if authorization.decision != "ALLOW":
            raise AuthorizationError("CAYU execution was not authorized by an ALLOW decision")
        try:
            submitted_at_text = self.governance.get_runtime_submission_recorded_at(
                intent_id,
                runtime_name="cayu",
                runtime_execution_id=runtime_id,
            )
            submitted_at = datetime.fromisoformat(
                submitted_at_text.replace("Z", "+00:00")
            )
            expiry = datetime.fromisoformat(
                authorization.expires_at.replace("Z", "+00:00")
            )
            revoked_at = (
                None if authorization.revoked_at is None
                else datetime.fromisoformat(
                    authorization.revoked_at.replace("Z", "+00:00")
                )
            )
        except (AttributeError, TypeError, ValueError):
            raise AuthorizationError("Execution authorization timestamps are invalid") from None
        if (
            submitted_at.tzinfo is None
            or expiry.tzinfo is None
            or expiry.astimezone(timezone.utc) <= submitted_at.astimezone(timezone.utc)
        ):
            raise AuthorizationError("Execution authorization was expired at submission")
        if (
            revoked_at is not None
            and (
                revoked_at.tzinfo is None
                or revoked_at.astimezone(timezone.utc) <= submitted_at.astimezone(timezone.utc)
            )
        ):
            raise AuthorizationError("Execution authorization was revoked before submission")

        if observed != "SUCCEEDED":
            raise ValidationError(
                "CAYU execution is terminal but lacks a verified success dossier; "
                "budget remains UNKNOWN for governed exception handling"
            )

        def read_artifact_with_renewal(task_id: str, artifact_id: str) -> bytes:
            self.governance.renew_reconciliation_claim(
                intent_id, worker_id=self.worker_id,
                fencing_token=claim.fencing_token,
                lease_seconds=self.lease_seconds,
            )
            return self.runtime.read_artifact(task_id, artifact_id)

        snapshot = self.snapshot_resolver(before)
        verified = verify_cayu_opportunity_evidence(
            raw,
            authorization=authorization,
            intent=before,
            snapshot=snapshot,
            artifact_reader=read_artifact_with_renewal,
        )
        reservation = self.budget.reconcile_execution(
            intent_id,
            worker_id=self.worker_id,
            fencing_token=claim.fencing_token,
            runtime_name="cayu",
            runtime_execution_id=runtime_id,
            terminal_status=observed,
            actual_tokens=verified.actual_tokens,
            actual_cost_microunits=verified.actual_cost_microunits,
            usage_digest=verified.usage_digest,
            evidence_digest=verified.evidence_digest,
        )
        return ReconciliationResult(
            "RECONCILED", intent_id, "cayu", runtime_id, observed, reservation
        )


__all__ = [
    "PersistedSnapshotResolver",
    "SCCOpportunityReconciliationAdapter",
    "verify_cayu_opportunity_evidence",
]
