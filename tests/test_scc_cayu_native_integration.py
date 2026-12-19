from __future__ import annotations

import unittest
import tempfile
from pathlib import Path

from scc_core.cayu_native_integration import (
    build_native_cayu_scc_integration,
)
from scc_core.budget_ledger import BudgetLedger
from scc_core.errors import ValidationError
from scc_core.execution_governance import ExecutionGovernanceStore
from scc_core.project_director import ProjectDirectorStore
from scc_core.governed_dispatch import DenyByDefaultExecutionPolicy
from scc_core.models import OperationRequest, OperationStatus, utc_now
from scc_core.store import SQLiteStore


class NativeCayuIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.store = SQLiteStore(self.root / "scc.sqlite3")

    def tearDown(self):
        self.temp.cleanup()

    def test_builds_native_ipc_runtime_without_connecting_or_starting_worker(self):
        socket_path = self.root / "cayu.sock"
        integration = build_native_cayu_scc_integration(
            self.store,
            socket_path=str(socket_path),
        )

        self.assertEqual(integration.runtime.runtime_name, "cayu")
        self.assertEqual(integration.transport.socket_path, str(socket_path))
        self.assertFalse(integration.dispatch.execution_enabled)
        self.assertIsInstance(
            integration.dispatch.policy,
            DenyByDefaultExecutionPolicy,
        )
        self.assertFalse(socket_path.exists())
        self.assertTrue(callable(integration.evidence_verifier))

    def test_native_integration_reuses_the_canonical_scc_stores(self):
        governance = ExecutionGovernanceStore(self.store.database)
        budget = BudgetLedger(self.store.database)
        director = ProjectDirectorStore(self.store.database)
        integration = build_native_cayu_scc_integration(
            self.store,
            socket_path=str(self.root / "cayu.sock"),
            governance=governance,
            budget=budget,
            director=director,
        )

        self.assertIs(integration.dispatch.governance, governance)
        self.assertIs(integration.dispatch.budget, budget)
        self.assertIs(integration.dispatch.director, director)

    def test_store_resolves_runtime_execution_to_one_scc_operation(self):
        project = self.store.create_project("Runtime correlation")
        task = self.store.create_task(project.project_id, "Opportunity review")
        payload = {
            "project_id": project.project_id,
            "plan_id": "plan-001",
            "scc_task_id": task.task_id,
            "request_id": "request-001",
            "authorization_ref": "authorization-001",
            "idea": "Review a governed opportunity.",
            "context": {},
        }
        identity = {
            "project_id": project.project_id,
            "task_id": task.task_id,
            "actor_id": "principal-001",
            "action": "opportunity.evaluate",
            "payload": payload,
        }
        request = OperationRequest(
            operation_id="operation-001",
            idempotency_key="idempotency-001",
            project_id=project.project_id,
            task_id=task.task_id,
            actor_id="principal-001",
            action="opportunity.evaluate",
            payload=payload,
            payload_digest=SQLiteStore.digest_payload(identity),
            created_at=utc_now(),
        )
        operation, created = self.store.create_operation(request)
        self.assertTrue(created)
        self.store.transition_operation(
            operation.operation_id,
            OperationStatus.QUEUED,
            runtime_name="cayu",
            runtime_execution_id="runtime-execution-001",
        )

        resolved = self.store.get_operation_by_runtime_execution_id(
            "runtime-execution-001"
        )
        self.assertEqual(resolved.operation_id, operation.operation_id)
        self.assertEqual(resolved.project_id, project.project_id)
        self.assertEqual(resolved.task_id, task.task_id)
        self.assertEqual(resolved.actor_id, "principal-001")
        persisted_request = self.store.get_operation_request(operation.operation_id)
        self.assertEqual(persisted_request.payload, payload)
        self.assertEqual(persisted_request.payload_digest, request.payload_digest)

    def test_requires_absolute_socket_path(self):
        with self.assertRaises(ValidationError):
            build_native_cayu_scc_integration(
                self.store,
                socket_path="relative/cayu.sock",
            )

    def test_requires_socket_configuration(self):
        with self.assertRaises(ValidationError):
            build_native_cayu_scc_integration(
                self.store,
                socket_path="",
            )


if __name__ == "__main__":
    unittest.main()
