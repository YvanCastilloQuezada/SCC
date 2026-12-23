from __future__ import annotations

import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from scc_core.errors import AuthorizationError
from scc_core.governed_dispatch import (
    DenyByDefaultExecutionPolicy,
    GovernedDispatchCoordinator,
)
from scc_core.models import OperationStatus
from scc_core.planning import PlannedTask
from scc_core.project_director import ProjectDirectorStore
from scc_core.governed_dispatch import DispatchPolicyDecision
from scc_core.runtime import RuntimeSubmission
from scc_core.store import SQLiteStore


class CountingRuntime:
    runtime_name = "test-runtime"

    def __init__(self):
        self.submit_calls = 0
        self.inspect_calls = 0

    def submit(self, request):
        self.submit_calls += 1
        return RuntimeSubmission(
            runtime_name="test-runtime",
            runtime_execution_id="test-execution-001",
            status="QUEUED",
        )

    def inspect(self, runtime_execution_id):
        self.inspect_calls += 1
        return {
            "runtime_execution_id": runtime_execution_id,
            "status": "UNKNOWN",
        }


class DenyPolicy:
    def __init__(self):
        self.calls = 0

    def evaluate(self, **kwargs):
        self.calls += 1
        from scc_core.governed_dispatch import DispatchPolicyDecision

        return DispatchPolicyDecision(
            decision="DENY",
            policy_version="test-deny-v1",
            limits={},
            expires_at=(
                datetime.now(timezone.utc) + timedelta(minutes=5)
            ).isoformat(),
        )


class AllowPolicy:
    def __init__(self):
        self.calls = 0

    def evaluate(self, **kwargs):
        self.calls += 1
        return DispatchPolicyDecision(
            decision="ALLOW",
            policy_version="test-allow-v1",
            limits={},
            expires_at=(datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat(),
        )


class LostAcknowledgementRuntime(CountingRuntime):
    def __init__(self):
        super().__init__()
        self.requests = []
        self.lose_first_ack = True

    def submit(self, request):
        self.submit_calls += 1
        self.requests.append(request)
        if self.lose_first_ack:
            self.lose_first_ack = False
            raise RuntimeError("simulated lost Cayu acknowledgement")
        return RuntimeSubmission(
            runtime_name="test-runtime",
            runtime_execution_id="cayu-task-recovered",
            status="QUEUED",
        )


class GovernedDispatchSafetyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.database = Path(self.temp.name) / "scc.sqlite3"
        self.store = SQLiteStore(self.database)
        self.runtime = CountingRuntime()

    def tearDown(self):
        self.temp.cleanup()

    def _ready_project_plan(self):
        project = self.store.create_project("Governed dispatch test")
        task = self.store.create_task(project.project_id, "Execute governed task")
        director = ProjectDirectorStore(self.database)
        objective = director.create_objective(project.project_id, "Execute safely")
        draft = director.create_plan_revision(
            objective.objective_id, [PlannedTask(task.task_id)]
        )
        plan = director.publish_plan_revision(draft.plan_id)
        return project, task, plan

    def _dispatch(self, coordinator, project, task, plan, key="dispatch-001"):
        return coordinator.dispatch(
            principal_id="test-principal",
            project_id=project.project_id,
            plan_id=plan.plan_id,
            task_id=task.task_id,
            action="code.change",
            payload={"value": "test"},
            idempotency_key=key,
        )

    def test_execution_disabled_blocks_before_runtime(self):
        coordinator = GovernedDispatchCoordinator(
            store=self.store,
            runtime=self.runtime,
            execution_enabled=False,
        )

        with self.assertRaises(AuthorizationError):
            coordinator.dispatch(
                principal_id="test-principal",
                project_id="project-test",
                plan_id="plan-test",
                task_id="task-test",
                action="code.change",
                payload={"value": "test"},
                idempotency_key="disabled-001",
            )

        self.assertEqual(self.runtime.submit_calls, 0)

    def test_default_policy_is_deny_by_default(self):
        coordinator = GovernedDispatchCoordinator(
            store=self.store,
            runtime=self.runtime,
            execution_enabled=True,
        )

        self.assertIsInstance(
            coordinator.policy,
            DenyByDefaultExecutionPolicy,
        )

    def test_deny_policy_never_submits_runtime(self):
        policy = DenyPolicy()
        project, task, plan = self._ready_project_plan()
        coordinator = GovernedDispatchCoordinator(
            store=self.store,
            runtime=self.runtime,
            policy=policy,
            execution_enabled=True,
        )

        with self.assertRaises(AuthorizationError):
            self._dispatch(coordinator, project, task, plan)

        self.assertEqual(policy.calls, 1)
        self.assertEqual(self.runtime.submit_calls, 0)

    def test_lost_cayu_ack_is_recovered_with_same_operation_identity(self):
        project, task, plan = self._ready_project_plan()
        runtime = LostAcknowledgementRuntime()
        policy = AllowPolicy()
        coordinator = GovernedDispatchCoordinator(
            store=self.store,
            runtime=runtime,
            policy=policy,
            execution_enabled=True,
        )

        with self.assertRaisesRegex(RuntimeError, "lost Cayu acknowledgement"):
            self._dispatch(coordinator, project, task, plan, "lost-ack-001")

        first_operation = self.store.get_operation_by_idempotency_key(
            project.project_id, "lost-ack-001"
        )
        self.assertEqual(first_operation.status, OperationStatus.UNKNOWN)
        self.assertEqual(runtime.submit_calls, 1)

        recovered = self._dispatch(
            coordinator, project, task, plan, "lost-ack-001"
        )
        self.assertEqual(recovered.status, OperationStatus.QUEUED)
        self.assertEqual(runtime.submit_calls, 2)
        self.assertEqual(
            runtime.requests[0].operation_id,
            runtime.requests[1].operation_id,
        )
        self.assertEqual(
            runtime.requests[0].payload_digest,
            runtime.requests[1].payload_digest,
        )
        self.assertEqual(policy.calls, 2)
        with sqlite3.connect(self.database) as connection:
            authorization_count = connection.execute(
                "SELECT COUNT(*) FROM execution_authorizations"
            ).fetchone()[0]
            intent = connection.execute(
                "SELECT state,runtime_execution_id FROM dispatch_intents WHERE project_id=? AND idempotency_key=?",
                (project.project_id, "lost-ack-001"),
            ).fetchone()
        self.assertEqual(authorization_count, 1)
        self.assertEqual(intent[0], "SUBMITTED")
        self.assertEqual(intent[1], "cayu-task-recovered")

    def test_stable_retry_does_not_create_another_authorization_or_submission(self):
        project, task, plan = self._ready_project_plan()
        policy = AllowPolicy()
        coordinator = GovernedDispatchCoordinator(
            store=self.store,
            runtime=self.runtime,
            policy=policy,
            execution_enabled=True,
        )

        first = self._dispatch(coordinator, project, task, plan, "stable-001")
        second = self._dispatch(coordinator, project, task, plan, "stable-001")

        self.assertEqual(first.operation_id, second.operation_id)
        self.assertEqual(self.runtime.submit_calls, 1)
        self.assertEqual(policy.calls, 1)
        with sqlite3.connect(self.database) as connection:
            authorization_count = connection.execute(
                "SELECT COUNT(*) FROM execution_authorizations"
            ).fetchone()[0]
        self.assertEqual(authorization_count, 1)


    def test_dispatch_consumes_exact_preapproved_authorization_without_policy_or_second_auth(self):
        project, task, plan = self._ready_project_plan()
        governance = __import__(
            "scc_core.execution_governance", fromlist=["ExecutionGovernanceStore"]
        ).ExecutionGovernanceStore(self.database)
        approved_digest = "snapshot-approved-request-digest"
        authorization = governance.authorize(
            project_id=project.project_id,
            plan_id=plan.plan_id,
            task_id=task.task_id,
            principal_id="test-principal",
            decision="ALLOW",
            policy_version="snapshot-policy-v1",
            approved_by="project-owner",
            limits={"allowed_actions": ["code.change"], "allowed_motor_ids": ["motor-approved"], "max_tokens": 100},
            expires_at=(datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat(),
            request_digest=approved_digest,
        )
        policy = DenyPolicy()
        coordinator = GovernedDispatchCoordinator(
            store=self.store, runtime=self.runtime, governance=governance,
            policy=policy, execution_enabled=True,
        )
        operation = coordinator.dispatch(
            principal_id="test-principal",
            project_id=project.project_id,
            plan_id=plan.plan_id,
            task_id=task.task_id,
            action="code.change",
            payload={"value": "approved payload", "authorization_ref": authorization.authorization_id},
            idempotency_key="snapshot-preapproved-001",
            authorization_id=authorization.authorization_id,
            authorization_request_digest=approved_digest,
            motor_id="motor-approved",
        )
        intent = coordinator.get_intent_for_operation(operation.operation_id)
        self.assertEqual(intent.authorization_id, authorization.authorization_id)
        self.assertEqual(policy.calls, 0)
        self.assertEqual(self.runtime.submit_calls, 1)
        with sqlite3.connect(self.database) as connection:
            count = connection.execute(
                "SELECT COUNT(*) FROM execution_authorizations"
            ).fetchone()[0]
        self.assertEqual(count, 1)
        persisted = governance.get_authorization(authorization.authorization_id)
        self.assertEqual(persisted.approved_by, "project-owner")

    def test_snapshot_dispatch_rejects_unapproved_motor_before_runtime(self):
        project, task, plan = self._ready_project_plan()
        from scc_core.execution_governance import ExecutionGovernanceStore
        governance = ExecutionGovernanceStore(self.database)
        authorization = governance.authorize(
            project_id=project.project_id, plan_id=plan.plan_id,
            task_id=task.task_id, principal_id="test-principal",
            decision="ALLOW", policy_version="snapshot-policy-v1",
            approved_by="project-owner",
            limits={"allowed_actions": ["code.change"], "allowed_motor_ids": ["motor-a"]},
            expires_at=(datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat(),
            request_digest="snapshot-approved-digest",
        )
        coordinator = GovernedDispatchCoordinator(
            store=self.store, runtime=self.runtime, governance=governance,
            policy=DenyPolicy(), execution_enabled=True,
        )
        with self.assertRaisesRegex(AuthorizationError, "does not allow this execution motor"):
            coordinator.dispatch(
                principal_id="test-principal", project_id=project.project_id,
                plan_id=plan.plan_id, task_id=task.task_id, action="code.change",
                payload={"value": "approved payload"}, idempotency_key="snapshot-motor-mismatch",
                authorization_id=authorization.authorization_id,
                authorization_request_digest="snapshot-approved-digest",
                motor_id="motor-b",
            )
        self.assertEqual(self.runtime.submit_calls, 0)

    def test_snapshot_retry_rejects_motor_changed_after_approval(self):
        project, task, plan = self._ready_project_plan()
        from scc_core.execution_governance import ExecutionGovernanceStore
        governance = ExecutionGovernanceStore(self.database)
        authorization = governance.authorize(
            project_id=project.project_id, plan_id=plan.plan_id,
            task_id=task.task_id, principal_id="test-principal",
            decision="ALLOW", policy_version="snapshot-policy-v1",
            approved_by="project-owner",
            limits={"allowed_actions": ["code.change"], "allowed_motor_ids": ["motor-a"]},
            expires_at=(datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat(),
            request_digest="snapshot-retry-digest",
        )
        coordinator = GovernedDispatchCoordinator(
            store=self.store, runtime=self.runtime, governance=governance,
            policy=DenyPolicy(), execution_enabled=True,
        )
        kwargs = dict(
            principal_id="test-principal", project_id=project.project_id,
            plan_id=plan.plan_id, task_id=task.task_id, action="code.change",
            payload={"value": "same payload"}, idempotency_key="snapshot-retry-motor",
            authorization_id=authorization.authorization_id,
            authorization_request_digest="snapshot-retry-digest",
        )
        coordinator.dispatch(**kwargs, motor_id="motor-a")
        with self.assertRaisesRegex(AuthorizationError, "does not allow this execution motor"):
            coordinator.dispatch(**kwargs, motor_id="motor-b")
        self.assertEqual(self.runtime.submit_calls, 1)

    def test_dispatch_rejects_preapproval_for_another_snapshot_without_runtime(self):
        project, task, plan = self._ready_project_plan()
        from scc_core.execution_governance import ExecutionGovernanceStore
        governance = ExecutionGovernanceStore(self.database)
        authorization = governance.authorize(
            project_id=project.project_id,
            plan_id=plan.plan_id,
            task_id=task.task_id,
            principal_id="test-principal",
            decision="ALLOW",
            policy_version="snapshot-policy-v1",
            approved_by="project-owner",
            limits={"allowed_actions": ["code.change"]},
            expires_at=(datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat(),
            request_digest="snapshot-A-digest",
        )
        coordinator = GovernedDispatchCoordinator(
            store=self.store, runtime=self.runtime, governance=governance,
            policy=AllowPolicy(), execution_enabled=True,
        )
        with self.assertRaises(AuthorizationError):
            coordinator.dispatch(
                principal_id="test-principal", project_id=project.project_id,
                plan_id=plan.plan_id, task_id=task.task_id, action="code.change",
                payload={"value": "payload"}, idempotency_key="snapshot-preapproved-002",
                authorization_id=authorization.authorization_id,
                authorization_request_digest="snapshot-B-digest",
                motor_id="motor-approved",
            )
        self.assertEqual(self.runtime.submit_calls, 0)

if __name__ == "__main__":
    unittest.main()
