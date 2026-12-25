from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from scc_core.cayu_opportunity_policy import (
    OpportunityEvaluationPolicy,
    build_execution_authorization_verifier,
)
from scc_core.errors import ValidationError
from scc_core.execution_governance import opportunity_request_digest


PAYLOAD = {
    "project_id": "project-001",
    "plan_id": "plan-001",
    "scc_task_id": "task-001",
    "request_id": "request-001",
    "authorization_ref": "approval-001",
    "idea": "Evaluate a governed opportunity.",
    "context": {"domain": "software"},
}


def _evaluate(policy, **overrides):
    values = {
        "principal_id": "principal-001",
        "project_id": "project-001",
        "plan_id": "plan-001",
        "task_id": "task-001",
        "action": "opportunity.evaluate",
        "payload": dict(PAYLOAD),
        "request_digest": "d" * 64,
    }
    values.update(overrides)
    return policy.evaluate(**values)


def test_policy_allows_only_verified_authorization_and_reserves_tokens():
    calls = []
    policy = OpportunityEvaluationPolicy(
        max_tokens=50000,
        authorization_ref_verifier=lambda *args: calls.append(args) or True,
    )

    decision = _evaluate(policy)

    assert decision.decision == "ALLOW"
    assert decision.limits == {"max_tokens": 50000}
    assert decision.reserved_tokens == 50000
    assert decision.reserved_cost_microunits is None
    assert calls == [(
        "project-001",
        "plan-001",
        "task-001",
        "principal-001",
        "approval-001",
        dict(PAYLOAD),
    )]
    assert datetime.fromisoformat(decision.expires_at).tzinfo is not None


def test_policy_accepts_only_explicit_snapshot_bound_metadata():
    calls = []
    policy = OpportunityEvaluationPolicy(
        max_tokens=50000,
        authorization_ref_verifier=lambda *args: calls.append(args) or True,
    )
    snapshot = {
        "contract": "scc.project_context_snapshot",
        "contract_version": "1.0",
        "snapshot_id": "pcs-001",
        "snapshot_digest": "sha256:" + "a" * 64,
    }
    payload = {
        **PAYLOAD,
        "baseline_approval_ref": "baseline-approval-001",
        "idempotency_key": "idem-001",
        "project_context_snapshot": snapshot,
    }

    decision = _evaluate(policy, payload=payload)

    assert decision.decision == "ALLOW"
    assert calls[0][-1] == payload


def test_policy_denies_missing_or_rejected_approval():
    policy = OpportunityEvaluationPolicy(
        max_tokens=50000,
        authorization_ref_verifier=lambda *args: False,
    )

    decision = _evaluate(policy)

    assert decision.decision == "DENY"
    assert decision.reserved_tokens is None
    assert decision.limits == {}


@pytest.mark.parametrize(
    "overrides",
    [
        {"action": "software.execute"},
        {"project_id": "other-project"},
        {"task_id": "other-task"},
        {"payload": {**PAYLOAD, "unexpected": True}},
        {"payload": {key: value for key, value in PAYLOAD.items() if key != "context"}},
        {"request_digest": "not-a-digest"},
    ],
)
def test_policy_denies_wrong_action_identity_or_payload(overrides):
    policy = OpportunityEvaluationPolicy(
        max_tokens=50000,
        authorization_ref_verifier=lambda *args: True,
    )

    assert _evaluate(policy, **overrides).decision == "DENY"


def test_policy_denies_if_approval_resolver_fails():
    def fail_closed(*args):
        raise RuntimeError("approval source unavailable")

    policy = OpportunityEvaluationPolicy(
        max_tokens=50000,
        authorization_ref_verifier=fail_closed,
    )

    assert _evaluate(policy).decision == "DENY"


def test_policy_requires_explicit_positive_token_budget_and_verifier():
    with pytest.raises(ValidationError):
        OpportunityEvaluationPolicy(
            max_tokens=0,
            authorization_ref_verifier=lambda *args: True,
        )
    with pytest.raises(ValidationError):
        OpportunityEvaluationPolicy(max_tokens=50000, authorization_ref_verifier=None)


def test_authorization_verifier_reads_and_binds_durable_scc_authorization():
    authorization = SimpleNamespace(
        authorization_id="approval-001",
        project_id="project-001",
        plan_id="plan-001",
        task_id="task-001",
        principal_id="principal-001",
        decision="ALLOW",
        revoked_at=None,
        expires_at=(datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat(),
        request_digest=opportunity_request_digest(
            project_id="project-001", plan_id="plan-001", scc_task_id="task-001",
            request_id="request-001", idea="Evaluate a governed opportunity.",
            context={"domain": "software"},
        ),
        limits={"allowed_actions": ["opportunity.evaluate"], "max_tokens": 50000},
    )

    class Governance:
        def get_authorization(self, authorization_id):
            assert authorization_id == "approval-001"
            return authorization

    verifier = build_execution_authorization_verifier(
        Governance(), required_max_tokens=40000
    )
    assert verifier(
        "project-001", "plan-001", "task-001", "principal-001",
        "approval-001", dict(PAYLOAD),
    ) is True
    assert verifier(
        "project-001", "plan-001", "task-001", "other-principal",
        "approval-001", dict(PAYLOAD),
    ) is False
    authorization.limits["allowed_actions"] = "opportunity.evaluate"
    assert verifier(
        "project-001", "plan-001", "task-001", "principal-001",
        "approval-001", dict(PAYLOAD),
    ) is False


def test_authorization_verifier_denies_expired_revoked_or_underfunded_records():
    authorization = SimpleNamespace(
        authorization_id="approval-001",
        project_id="project-001",
        plan_id="plan-001",
        task_id="task-001",
        principal_id="principal-001",
        decision="ALLOW",
        revoked_at=None,
        expires_at=(datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat(),
        request_digest=opportunity_request_digest(
            project_id="project-001", plan_id="plan-001", scc_task_id="task-001",
            request_id="request-001", idea="Evaluate a governed opportunity.",
            context={"domain": "software"},
        ),
        limits={"allowed_actions": ["opportunity.evaluate"], "max_tokens": 30000},
    )

    class Governance:
        def get_authorization(self, authorization_id):
            return authorization

    verifier = build_execution_authorization_verifier(
        Governance(), required_max_tokens=40000
    )
    args = (
        "project-001", "plan-001", "task-001", "principal-001",
        "approval-001", dict(PAYLOAD),
    )
    assert verifier(*args) is False
    authorization.limits["max_tokens"] = 50000
    authorization.revoked_at = datetime.now(timezone.utc).isoformat()
    assert verifier(*args) is False
    authorization.revoked_at = None
    authorization.expires_at = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
    assert verifier(*args) is False
