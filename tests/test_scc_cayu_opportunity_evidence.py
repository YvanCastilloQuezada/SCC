from __future__ import annotations

import hashlib
import json
from types import SimpleNamespace

import pytest

from scc_core.cayu_evidence_verifier import (
    _canonical_json,
    build_cayu_opportunity_evidence_verifier,
    verify_cayu_opportunity_evidence,
)
from scc_core.cayu_execution_evidence import CayuEvidenceError
from scc_core.execution_governance import opportunity_request_digest


IDENTITY = {
    "operation_id": "operation-001",
    "project_id": "project-001",
    "task_id": "task-001",
    "actor_id": "principal-001",
    "action": "opportunity.evaluate",
    "payload_digest": "d" * 64,
}
RUNTIME_ID = "cayu-runtime-001"
REQUEST_PAYLOAD = {
    "project_id": IDENTITY["project_id"],
    "plan_id": "plan-001",
    "scc_task_id": IDENTITY["task_id"],
    "request_id": "request-001",
    "authorization_ref": "authorization-001",
    "authorization_id": "authorization-001",
    "approved_by": "owner-001",
    "execution_principal": IDENTITY["actor_id"],
    "dispatch_intent_ref": "intent-001",
    "idea": "A governed opportunity.",
    "context": {},
}
REQUEST_PAYLOAD["request_digest"] = opportunity_request_digest(
    project_id=REQUEST_PAYLOAD["project_id"],
    plan_id=REQUEST_PAYLOAD["plan_id"],
    scc_task_id=REQUEST_PAYLOAD["scc_task_id"],
    request_id=REQUEST_PAYLOAD["request_id"],
    idea=REQUEST_PAYLOAD["idea"],
    context=REQUEST_PAYLOAD["context"],
)


def _usage():
    step = {
        "usage_available": True,
        "input_tokens": 10,
        "output_tokens": 5,
        "reasoning_tokens": 1,
        "cached_input_tokens": 2,
        "total_tokens": 15,
        "model_calls": 1,
        "unmeasured_model_calls": 0,
    }
    steps = {
        name: dict(step)
        for name in ("strategic", "technical", "financial", "red_team", "integrator")
    }
    return {
        "contract": "cayu.model-usage.v1",
        "measurement_status": "MEASURED",
        "input_tokens": 50,
        "output_tokens": 25,
        "reasoning_tokens": 5,
        "cached_input_tokens": 10,
        "total_tokens": 75,
        "model_calls": 5,
        "unmeasured_model_calls": 0,
        "steps": steps,
    }


def _fixture():
    body = {
        "contract": "scc.opportunity.evaluation.v1",
        "project_id": REQUEST_PAYLOAD["project_id"],
        "plan_id": REQUEST_PAYLOAD["plan_id"],
        "scc_task_id": REQUEST_PAYLOAD["scc_task_id"],
        "request_id": REQUEST_PAYLOAD["request_id"],
        "authorization_ref": REQUEST_PAYLOAD["authorization_ref"],
        "idea": REQUEST_PAYLOAD["idea"],
        "opinions": {
            "strategic": {},
            "technical": {},
            "financial": {},
        },
        "red_team": {},
        "integrator": {"recommendation": "NO_GO"},
        "phase_status": {
            "1_independent_assessments": "COMPLETED",
            "2_adversarial_review": "COMPLETED",
            "3_integrator_synthesis": "COMPLETED",
            "4_contract_verification": "VERIFIED",
            "5_scc_governance_handoff": "PENDING_SCC_DECISION",
        },
        "verification_status": "VERIFIED",
        "human_decision_required": True,
        "created_at": "2026-12-19T00:00:00+00:00",
    }
    dossier_digest = hashlib.sha256(_canonical_json(body)).hexdigest()
    dossier = {**body, "digest_sha256": dossier_digest}
    content = json.dumps(
        dossier,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    content_digest = hashlib.sha256(content).hexdigest()
    usage = _usage()
    usage_digest = hashlib.sha256(_canonical_json(usage)).hexdigest()
    receipt = {
        "receipt_contract": "scc.opportunity.dossier.receipt.v1",
        "project_id": REQUEST_PAYLOAD["project_id"],
        "plan_id": REQUEST_PAYLOAD["plan_id"],
        "scc_task_id": REQUEST_PAYLOAD["scc_task_id"],
        "request_id": REQUEST_PAYLOAD["request_id"],
        "authorization_ref": REQUEST_PAYLOAD["authorization_ref"],
        "authorization_id": REQUEST_PAYLOAD["authorization_id"],
        "approved_by": REQUEST_PAYLOAD["approved_by"],
        "execution_principal": REQUEST_PAYLOAD["execution_principal"],
        "dispatch_intent_ref": REQUEST_PAYLOAD["dispatch_intent_ref"],
        "request_digest": REQUEST_PAYLOAD["request_digest"],
        "task_id": RUNTIME_ID,
        "artifact_store_id": "local-test-store",
        "artifact_id": "art_" + "1" * 32,
        "dossier_digest_sha256": dossier_digest,
        "content_digest_sha256": content_digest,
        "readback_verified": True,
        "verification_status": "VERIFIED",
        "delivery_status": "PUBLISHED",
        "human_decision_required": True,
        "funding_authorized": False,
        "external_side_effects_allowed": False,
        "usage": usage,
        "usage_digest_sha256": usage_digest,
    }
    scc = dict(IDENTITY)
    result = {
        "status": "READY_FOR_SCC_REVIEW",
        "operation_id": IDENTITY["operation_id"],
        "project_id": IDENTITY["project_id"],
        "task_id": IDENTITY["task_id"],
        "runtime_execution_id": RUNTIME_ID,
        "actor_id": IDENTITY["actor_id"],
        "payload_digest": IDENTITY["payload_digest"],
        "authorization_id": REQUEST_PAYLOAD["authorization_id"],
        "approved_by": REQUEST_PAYLOAD["approved_by"],
        "execution_principal": REQUEST_PAYLOAD["execution_principal"],
        "dispatch_intent_ref": REQUEST_PAYLOAD["dispatch_intent_ref"],
        "request_digest": REQUEST_PAYLOAD["request_digest"],
        "receipt": receipt,
        "usage": usage,
        "usage_digest_sha256": usage_digest,
    }
    raw = {
        "id": RUNTIME_ID,
        "runtime_execution_id": RUNTIME_ID,
        "task_type": "scc.opportunity.evaluate",
        "status": "completed",
        "scc_status": "SUCCEEDED",
        "scc": scc,
        "result": result,
    }
    authorization = SimpleNamespace(
        authorization_id=REQUEST_PAYLOAD["authorization_id"],
        approved_by=REQUEST_PAYLOAD["approved_by"],
        principal_id=REQUEST_PAYLOAD["execution_principal"],
        request_digest=REQUEST_PAYLOAD["request_digest"],
        project_id=REQUEST_PAYLOAD["project_id"],
        plan_id=REQUEST_PAYLOAD["plan_id"],
        task_id=REQUEST_PAYLOAD["scc_task_id"],
    )
    intent = SimpleNamespace(
        intent_id=REQUEST_PAYLOAD["dispatch_intent_ref"],
        authorization_id=authorization.authorization_id,
        request_digest=authorization.request_digest,
        runtime_name="cayu",
        runtime_execution_id=RUNTIME_ID,
    )
    governance = SimpleNamespace(
        get_authorization=lambda authorization_id: authorization,
        get_intent=lambda intent_id: intent,
    )
    request = SimpleNamespace(
        governance=governance,
        operation_id=IDENTITY["operation_id"],
        project_id=IDENTITY["project_id"],
        task_id=IDENTITY["task_id"],
        actor_id=IDENTITY["actor_id"],
        action=IDENTITY["action"],
        payload_digest=IDENTITY["payload_digest"],
        payload=dict(REQUEST_PAYLOAD),
    )
    context = SimpleNamespace(
        runtime_execution_id=RUNTIME_ID,
        **IDENTITY,
    )
    artifact = {
        "runtime_execution_id": RUNTIME_ID,
        **IDENTITY,
        "artifact_id": "art_" + "1" * 32,
        "artifact_store_id": "local-test-store",
        "filename": "opportunity-dossier.json",
        "content_type": "application/json",
        "size_bytes": len(content),
        "content_digest_sha256": content_digest,
        "dossier_digest_sha256": dossier_digest,
        "receipt": receipt,
        "content_bytes": content,
    }
    return raw, context, request, artifact


def test_verifies_scc_identity_dossier_digest_and_measured_tokens():
    raw, context, request, artifact = _fixture()

    evidence = verify_cayu_opportunity_evidence(
        raw,
        context,
        request=request,
        artifact_reader=lambda runtime_id, artifact_id: artifact,
        governance=request.governance,
    )

    assert evidence.actual_tokens == 75
    assert evidence.actual_cost_microunits is None
    assert evidence.usage_digest.startswith("sha256:")
    assert evidence.evidence_digest.startswith("sha256:")


def test_rejects_unmeasured_model_usage():
    raw, context, request, artifact = _fixture()
    raw["result"]["usage"]["measurement_status"] = "INCOMPLETE"
    raw["result"]["receipt"]["usage"]["measurement_status"] = "INCOMPLETE"
    digest = hashlib.sha256(_canonical_json(raw["result"]["usage"])).hexdigest()
    raw["result"]["usage_digest_sha256"] = digest
    raw["result"]["receipt"]["usage_digest_sha256"] = digest
    artifact["receipt"] = raw["result"]["receipt"]

    with pytest.raises(CayuEvidenceError, match="usage is incomplete"):
        verify_cayu_opportunity_evidence(
            raw, context, request=request,
            artifact_reader=lambda runtime_id, artifact_id: artifact,
            governance=request.governance,
        )


def test_rejects_artifact_bytes_changed_after_publication():
    raw, context, request, artifact = _fixture()
    artifact["content_bytes"] += b"tampered"

    with pytest.raises(CayuEvidenceError, match="content or metadata digest"):
        verify_cayu_opportunity_evidence(
            raw, context, request=request,
            artifact_reader=lambda runtime_id, artifact_id: artifact,
            governance=request.governance,
        )


def test_builder_loads_operation_from_scc_store():
    raw, context, request, artifact = _fixture()
    seen = []

    class FakeStore:
        governance = request.governance

        def get_operation_request(self, operation_id):
            seen.append(operation_id)
            return request

    verifier = build_cayu_opportunity_evidence_verifier(
        store=FakeStore(),
        artifact_reader=lambda runtime_id, artifact_id: artifact,
    )
    evidence = verifier(raw, context)

    assert seen == [IDENTITY["operation_id"]]
    assert evidence.actual_tokens == 75
