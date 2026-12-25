from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from scc_core.opportunity_reconciliation import (
    SCCOpportunityReconciliationAdapter,
    verify_cayu_opportunity_evidence,
)
from scc_core.errors import ConflictError, ValidationError


def _canonical(value):
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _fixture():
    auth = SimpleNamespace(
        authorization_id="auth-1",
        decision="ALLOW",
        expires_at="2026-12-19T12:30:00+00:00",
        revoked_at="2026-12-19T12:20:00+00:00",
        policy_version="opc-v1",
        limits={"max_tokens": 1000},
    )
    intent = SimpleNamespace(
        intent_id="intent-1",
        authorization_id="auth-1",
        project_id="project-1",
        plan_id="plan-1",
        task_id="scc-task-1",
        request_digest="a" * 64,
        runtime_name="cayu",
        runtime_execution_id="cayu-task-1",
        state="RECONCILING",
        fencing_token=7,
        updated_at="2026-12-19T12:25:00+00:00",
    )
    snapshot = {
        "snapshot_id": "pcs-1",
        "project": {"project_id": "project-1", "plan_id": "plan-1"},
        "request": {"principal_id": "principal-1", "task_id": "scc-task-1", "idempotency_key": "request-1"},
    }
    snapshot["snapshot_digest"] = "sha256:" + _sha(_canonical(snapshot))
    task_input = {
        "project_id": "project-1",
        "plan_id": "plan-1",
        "scc_task_id": "scc-task-1",
        "request_id": "request-1",
        "authorization_ref": "auth-1",
        "dispatch_intent_ref": "intent-1",
        "request_digest": "a" * 64,
        "idea": "Evaluate a service",
        "context": {"snapshot_id": snapshot["snapshot_id"], "snapshot_digest": snapshot["snapshot_digest"]},
    }
    task_metadata = {
        "scc_dispatch_intent_id": "intent-1",
        "scc_authorization_id": "auth-1",
        "scc_request_digest": "a" * 64,
    }
    steps = {}
    for role in ("strategic", "technical", "financial", "red_team", "integrator"):
        steps[role] = {
            "input_tokens": 1,
            "output_tokens": 2,
            "reasoning_tokens": 0,
            "cached_input_tokens": 0,
            "total_tokens": 3,
            "model_calls": 1,
            "unmeasured_model_calls": 0,
            "usage_available": True,
        }
    usage = {
        "contract": "cayu.model-usage.v1",
        "measurement_status": "MEASURED",
        "steps": steps,
        "input_tokens": 5,
        "output_tokens": 10,
        "reasoning_tokens": 0,
        "cached_input_tokens": 0,
        "total_tokens": 15,
        "model_calls": 5,
        "unmeasured_model_calls": 0,
    }
    agents = {
        "strategic": "opc.strategy",
        "technical": "sdlc.technical_feasibility",
        "financial": "sdlc.financial_feasibility",
    }
    opinions = {}
    for role, agent_id in agents.items():
        opinion = {
            "role": role,
            "agent_id": agent_id,
            "position": "CONDITIONAL",
            "summary": f"{role} assessment",
            "evidence": [{"claim": "A testable claim", "source_ref": "source-1"}],
            "assumptions": [],
            "risks": [],
            "questions": [],
            "confidence": 0.7,
            "session_ref": f"session-{role}",
        }
        opinion["digest_sha256"] = _sha(_canonical(opinion))
        opinions[role] = opinion

    red_team = {
        "agent_id": "sdlc.red_team",
        "session_ref": "session-red-team",
        "summary": "Adversarial review",
        "objections": ["Validate the key assumption"],
        "unresolved_questions": ["Who owns implementation?"],
        "risks": ["Execution risk"],
        "affected_opinions": ["strategic"],
    }
    red_team["digest_sha256"] = _sha(_canonical(red_team))
    integrator = {
        "agent_id": "sdlc.committee_moderator",
        "session_ref": "session-integrator",
        "recommendation": "PIVOT",
        "executive_summary": "Proceed only after validation",
        "evidence": [{"claim": "A testable claim", "source_ref": "source-1"}],
        "assumptions": [],
        "risks": ["Execution risk"],
        "unresolved_questions": ["Who owns implementation?"],
        "opinion_digests": {
            role: opinions[role]["digest_sha256"] for role in agents
        },
        "red_team_digest": red_team["digest_sha256"],
    }
    integrator["digest_sha256"] = _sha(_canonical(integrator))
    dossier = {
        "contract": "scc.opportunity.evaluation.v1",
        "project_id": "project-1",
        "plan_id": "plan-1",
        "scc_task_id": "scc-task-1",
        "request_id": "request-1",
        "authorization_ref": "auth-1",
        "snapshot_id": snapshot["snapshot_id"],
        "snapshot_digest": snapshot["snapshot_digest"],
        "idea": "Evaluate a service",
        "opinions": opinions,
        "red_team": red_team,
        "integrator": integrator,
        "phase_status": {
            "1_independent_assessments": "COMPLETED",
            "2_adversarial_review": "COMPLETED",
            "3_integrator_synthesis": "COMPLETED",
            "4_contract_verification": "VERIFIED",
            "5_scc_governance_handoff": "PENDING_SCC_DECISION",
        },
        "verification_status": "VERIFIED",
        "human_decision_required": True,
        "created_at": "2026-12-19T12:00:00+00:00",
    }
    dossier["digest_sha256"] = _sha(_canonical(dossier))
    content = _canonical(dossier)
    content_digest = _sha(content)
    usage_digest = _sha(_canonical(usage))
    receipt = {
        "receipt_contract": "scc.opportunity.dossier.receipt.v1",
        "project_id": "project-1",
        "plan_id": "plan-1",
        "scc_task_id": "scc-task-1",
        "request_id": "request-1",
        "authorization_ref": "auth-1",
        "snapshot_id": snapshot["snapshot_id"],
        "snapshot_digest": snapshot["snapshot_digest"],
        "task_id": "cayu-task-1",
        "artifact_id": "artifact-1",
        "artifact_store_id": "store-1",
        "dossier_digest_sha256": dossier["digest_sha256"],
        "snapshot_id": snapshot["snapshot_id"],
        "snapshot_digest": snapshot["snapshot_digest"],
        "content_digest_sha256": content_digest,
        "readback_verified": True,
        "verification_status": "VERIFIED",
        "delivery_status": "PUBLISHED",
        "human_decision_required": True,
        "funding_authorized": False,
        "external_side_effects_allowed": False,
    }
    result = {
        "status": "READY_FOR_SCC_REVIEW",
        "workflow": "scc-opportunity-evaluation-five-phase",
        "workflow_status": "COMPLETED",
        "authorization_id": "auth-1",
        "dispatch_intent_id": "intent-1",
        "runtime_execution_id": "cayu-task-1",
        "project_id": "project-1",
        "plan_id": "plan-1",
        "scc_task_id": "scc-task-1",
        "request_digest": "a" * 64,
        "policy_version": "opc-v1",
        "task_id": "cayu-task-1",
        "human_decision_required": True,
        "artifact_id": "artifact-1",
        "artifact_store_id": "store-1",
        "dossier_digest": dossier["digest_sha256"],
        "snapshot_id": snapshot["snapshot_id"],
        "snapshot_digest": snapshot["snapshot_digest"],
        "receipt": receipt,
        "usage": usage,
    }
    raw = {
        "id": "cayu-task-1",
        "task_type": "scc.opportunity.evaluate",
        "status": "completed",
        "input": task_input,
        "metadata": task_metadata,
        "result": result,
    }
    artifact = {
        "runtime_execution_id": "cayu-task-1",
        "artifact_id": "artifact-1",
        "artifact_store_id": "store-1",
        "filename": "opportunity-dossier.json",
        "content_type": "application/json",
        "size_bytes": len(content),
        "content_digest_sha256": content_digest,
        "dossier_digest_sha256": dossier["digest_sha256"],
        "snapshot_id": snapshot["snapshot_id"],
        "snapshot_digest": snapshot["snapshot_digest"],
        "receipt": receipt,
        "content_bytes": content,
    }
    return auth, intent, raw, artifact, snapshot


def test_verifier_binds_task_receipt_artifact_and_measured_usage():
    auth, intent, raw, artifact, snapshot = _fixture()
    verified = verify_cayu_opportunity_evidence(
        raw, authorization=auth, intent=intent, snapshot=snapshot,
        artifact_reader=lambda task_id, artifact_id: artifact,
    )
    assert verified.actual_tokens == 15
    assert verified.actual_cost_microunits is None
    assert verified.usage_digest.startswith("sha256:")
    assert verified.evidence_digest.startswith("sha256:")


def test_verifier_rejects_artifact_bytes_that_do_not_match_receipt():
    auth, intent, raw, artifact, snapshot = _fixture()
    artifact = dict(artifact, content_bytes=b"tampered")
    with pytest.raises(ConflictError, match="artifact bytes do not match|content_digest"):
        verify_cayu_opportunity_evidence(
            raw, authorization=auth, intent=intent,
            snapshot=snapshot,
            artifact_reader=lambda task_id, artifact_id: artifact,
        )


def test_verifier_rejects_receipt_snapshot_substitution():
    auth, intent, raw, artifact, snapshot = _fixture()
    raw = json.loads(json.dumps(raw))
    raw["result"]["receipt"]["snapshot_digest"] = "sha256:" + "0" * 64
    with pytest.raises(ConflictError, match="snapshot_digest"):
        verify_cayu_opportunity_evidence(
            raw, authorization=auth, intent=intent, snapshot=snapshot,
            artifact_reader=lambda _task_id, _artifact_id: artifact,
        )


def test_verifier_rejects_snapshot_digest_tampering():
    auth, intent, raw, artifact, snapshot = _fixture()
    snapshot = dict(snapshot, snapshot_digest="sha256:" + "0" * 64)
    with pytest.raises(ValidationError, match="Snapshot is invalid"):
        verify_cayu_opportunity_evidence(
            raw, authorization=auth, intent=intent, snapshot=snapshot,
            artifact_reader=lambda _task_id, _artifact_id: artifact,
        )


def test_reconciliation_settles_only_after_verified_evidence():
    auth, intent, raw, artifact, snapshot = _fixture()

    class Governance:
        def get_intent(self, _intent_id):
            return SimpleNamespace(**{**intent.__dict__, "state": "SUBMITTED"})

        def claim_reconciliation(self, _intent_id, *, worker_id, lease_seconds):
            return intent

        def get_runtime_submission_recorded_at(self, _intent_id, *, runtime_name, runtime_execution_id):
            assert runtime_name == "cayu"
            assert runtime_execution_id == "cayu-task-1"
            return "2026-12-19T12:00:00+00:00"

        def get_authorization(self, _authorization_id):
            return auth

    class Budget:
        def __init__(self):
            self.unknown = []
            self.settled = None

        def mark_unknown(self, intent_id, *, reason):
            self.unknown.append((intent_id, reason))

        def reconcile_execution(self, intent_id, **kwargs):
            self.settled = (intent_id, kwargs)
            return SimpleNamespace(state="SETTLED", actual_tokens=kwargs["actual_tokens"])

    class Runtime:
        def inspect_task(self, _runtime_id):
            return raw

        def read_artifact(self, _runtime_id, _artifact_id):
            return artifact

    budget = Budget()
    adapter = SCCOpportunityReconciliationAdapter(
        runtime=Runtime(), governance=Governance(), budget=budget,
        worker_id="reconciler-1",
        snapshot_resolver=lambda _intent: snapshot,
    )
    result = adapter.reconcile("intent-1")
    assert result.outcome == "RECONCILED"
    assert result.observed_status == "SUCCEEDED"
    assert budget.unknown and budget.settled is not None
    assert budget.settled[1]["fencing_token"] == 7
    assert budget.settled[1]["actual_tokens"] == 15


def test_reconciliation_does_not_settle_when_artifact_is_tampered():
    auth, intent, raw, artifact, snapshot = _fixture()
    artifact = dict(artifact, content_bytes=b"tampered")

    class Governance:
        def get_intent(self, _intent_id):
            return SimpleNamespace(**{**intent.__dict__, "state": "SUBMITTED"})

        def claim_reconciliation(self, _intent_id, *, worker_id, lease_seconds):
            return intent

        def get_runtime_submission_recorded_at(self, _intent_id, *, runtime_name, runtime_execution_id):
            assert runtime_name == "cayu"
            assert runtime_execution_id == "cayu-task-1"
            return "2026-12-19T12:00:00+00:00"

        def get_authorization(self, _authorization_id):
            return auth

    class Budget:
        def __init__(self):
            self.settled = False

        def mark_unknown(self, _intent_id, *, reason):
            pass

        def reconcile_execution(self, *_args, **_kwargs):
            self.settled = True

    class Runtime:
        def inspect_task(self, _runtime_id):
            return raw

        def read_artifact(self, _runtime_id, _artifact_id):
            return artifact

    budget = Budget()
    adapter = SCCOpportunityReconciliationAdapter(
        runtime=Runtime(), governance=Governance(), budget=budget,
        worker_id="reconciler-1",
        snapshot_resolver=lambda _intent: snapshot,
    )
    with pytest.raises(ConflictError):
        adapter.reconcile("intent-1")
    assert budget.settled is False

    
def test_reconciliation_renews_live_fenced_claim_before_artifact_read():
    auth, intent, raw, artifact, snapshot = _fixture()
    calls = []

    class Governance:
        def get_intent(self, _intent_id):
            return SimpleNamespace(**{**intent.__dict__, "state": "SUBMITTED"})

        def claim_reconciliation(self, _intent_id, *, worker_id, lease_seconds):
            return intent

        def renew_reconciliation_claim(self, _intent_id, *, worker_id, fencing_token, lease_seconds):
            calls.append((worker_id, fencing_token, lease_seconds))
            return intent

        def get_runtime_submission_recorded_at(self, _intent_id, *, runtime_name, runtime_execution_id):
            return "2026-12-19T12:00:00+00:00"

        def get_authorization(self, _authorization_id):
            return auth

    class Budget:
        def mark_unknown(self, _intent_id, *, reason):
            pass

        def reconcile_execution(self, intent_id, **kwargs):
            return SimpleNamespace(state="SETTLED")

    class Runtime:
        def inspect_task(self, _runtime_id):
            return raw

        def read_artifact(self, _runtime_id, _artifact_id):
            return artifact

    adapter = SCCOpportunityReconciliationAdapter(
        runtime=Runtime(), governance=Governance(), budget=Budget(),
        worker_id="reconciler-renew", lease_seconds=90,
        snapshot_resolver=lambda _intent: snapshot,
    )
    result = adapter.reconcile("intent-1")
    assert result.outcome == "RECONCILED"
    assert calls == [("reconciler-renew", 7, 90)]

