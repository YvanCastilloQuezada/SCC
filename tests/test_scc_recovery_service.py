from __future__ import annotations

import unittest
from unittest.mock import Mock

from scc_core.errors import AuthorizationError
from scc_core.recovery_service import (
    AuthenticatedPrincipal,
    RecoveryGovernanceService,
)
from scc_core.recovery_approvals import RecoveryApprovalStore
from scc_core.recovery_orchestrator import RecoveryOrchestrator


class RecoveryGovernanceServiceTests(unittest.TestCase):
    def setUp(self):
        self.orchestrator = Mock(spec=RecoveryOrchestrator)
        self.approvals = Mock(spec=RecoveryApprovalStore)
        self.worker = Mock()
        self.worker.max_batch_size = 10
        self.worker.run_batch = Mock()
        self.service = RecoveryGovernanceService(
            self.orchestrator, self.approvals, self.worker
        )

    def principal(self, *permissions):
        return AuthenticatedPrincipal(
            principal_id="operator-17",
            permissions=frozenset(permissions),
            issuer="test-authenticator",
        )

    def test_rejects_untrusted_or_missing_principal_before_any_call(self):
        with self.assertRaises(AuthorizationError):
            self.service.prepare({"principal_id": "forged", "permissions": ["recovery:plan"]})
        self.orchestrator.prepare.assert_not_called()

    def test_plan_permission_is_separate(self):
        with self.assertRaises(AuthorizationError):
            self.service.prepare(self.principal("recovery:execute"))
        self.orchestrator.prepare.assert_not_called()

    def test_prepare_requires_plan_permission_and_forwards_bounds(self):
        expected = object()
        self.orchestrator.prepare.return_value = expected
        result = self.service.prepare(
            self.principal("recovery:plan"), limit=7, offset=14
        )
        self.assertIs(result, expected)
        self.orchestrator.prepare.assert_called_once_with(limit=7, offset=14)

    def test_approval_identity_comes_from_principal_not_caller_argument(self):
        plan = object()
        self.service.create_approval(
            self.principal("recovery:approve"),
            plan=plan,
            approved_intent_ids=("intent-1",),
            reason="Reviewed incident",
            expires_at="2030-01-01T00:00:00+00:00",
        )
        kwargs = self.approvals.create.call_args.kwargs
        self.assertEqual(kwargs["approver_id"], "operator-17")
        self.assertEqual(kwargs["approver_id"], self.principal("recovery:approve").principal_id)

    def test_cannot_approve_without_approval_permission(self):
        with self.assertRaises(AuthorizationError):
            self.service.create_approval(
                self.principal("recovery:plan"),
                plan=object(),
                approved_intent_ids=("intent-1",),
                reason="Reviewed",
                expires_at="2030-01-01T00:00:00+00:00",
            )
        self.approvals.create.assert_not_called()

    def test_revoke_identity_comes_from_principal(self):
        self.service.revoke_approval(
            self.principal("recovery:revoke"),
            approval_id="rap-1",
            reason="Approval no longer valid",
        )
        self.approvals.revoke.assert_called_once_with(
            "rap-1", actor_id="operator-17", reason="Approval no longer valid"
        )

    def test_execution_requires_execute_permission_and_uses_durable_approval(self):
        plan = object()
        expected = object()
        self.orchestrator.execute_with_approval.return_value = expected
        result = self.service.execute(
            self.principal("recovery:execute"),
            plan=plan,
            approval_id="rap-1",
        )
        self.assertIs(result, expected)
        self.approvals.record_execution_request.assert_called_once_with(
            "rap-1", executor_id="operator-17"
        )
        self.orchestrator.execute_with_approval.assert_called_once_with(
            plan,
            approval_id="rap-1",
            approval_store=self.approvals,
            worker=self.worker,
        )

    def test_execution_without_permission_never_reaches_orchestrator(self):
        with self.assertRaises(AuthorizationError):
            self.service.execute(
                self.principal("recovery:plan"),
                plan=object(),
                approval_id="rap-1",
            )
        self.orchestrator.execute_with_approval.assert_not_called()

    def test_principal_requires_immutable_permission_set(self):
        with self.assertRaises(Exception):
            AuthenticatedPrincipal(
                principal_id="operator-17",
                permissions={"recovery:execute"},
                issuer="test-authenticator",
            )


if __name__ == "__main__":
    unittest.main()
