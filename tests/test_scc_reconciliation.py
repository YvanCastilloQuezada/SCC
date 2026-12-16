from __future__ import annotations

import hashlib
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from scc_core.budget_ledger import BudgetLedger
from scc_core.errors import ConflictError, ValidationError
from scc_core.execution_governance import ExecutionGovernanceStore
from scc_core.planning import PlannedTask
from scc_core.project_director import ProjectDirectorStore
from scc_core.reconciliation import CayuReconciliationAdapter, VerifiedExecutionEvidence
from scc_core.runtime import CayuRuntimeAdapter
from scc_core.store import SQLiteStore


def digest(value: str) -> str:
    return "sha256:" + hashlib.sha256(value.encode()).hexdigest()


class FakeCayuTransport:
    def __init__(self, response):
        self.response = response
        self.inspected = []

    def submit_task(self, payload):
        raise AssertionError("Reconciliation must never submit or resubmit")

    def inspect_task(self, runtime_execution_id):
        self.inspected.append(runtime_execution_id)
        return dict(self.response)


class CayuReconciliationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = Path(self.temp.name) / "scc.sqlite3"
        core = SQLiteStore(self.db)
        project = core.create_project("Reconciliation")
        task = core.create_task(project.project_id, "Existing execution")
        director = ProjectDirectorStore(self.db)
        objective = director.create_objective(project.project_id, "Recover execution")
        plan = director.create_plan_revision(objective.objective_id, [PlannedTask(task.task_id)])
        plan = director.publish_plan_revision(plan.plan_id)
        self.governance = ExecutionGovernanceStore(self.db)
        auth = self.governance.authorize(
            project_id=project.project_id, plan_id=plan.plan_id, task_id=task.task_id,
            principal_id="reconciler-test", decision="ALLOW", policy_version="v1",
            limits={"max_tokens": 1000, "max_cost_microunits": 5000},
            expires_at=(datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat(),
            request_digest="existing-run-digest",
        )
        self.intent, _ = self.governance.create_intent(
            auth.authorization_id, idempotency_key="existing-run",
            request_digest="existing-run-digest",
        )
        self.budget = BudgetLedger(self.db)
        self.budget.reserve(
            self.intent.intent_id, reserved_tokens=800, reserved_cost_microunits=4000
        )
        submit = self.governance.claim_intent(self.intent.intent_id, worker_id="submitter")
        self.governance.mark_submission_started(
            self.intent.intent_id, worker_id="submitter",
            fencing_token=submit.fencing_token,
        )
        self.governance.record_runtime_submission(
            self.intent.intent_id, runtime_name="cayu",
            runtime_execution_id="cayu-task-existing", status="UNKNOWN",
        )
        self.budget.mark_unknown(self.intent.intent_id, reason="response lost")

    def tearDown(self):
        self.temp.cleanup()

    def verifier(self, raw):
        self.assertEqual(raw["id"], "cayu-task-existing")
        return VerifiedExecutionEvidence(
            actual_tokens=321, actual_cost_microunits=1234,
            usage_digest=digest("usage"), evidence_digest=digest("terminal-record"),
        )

    def adapter(self, response, verifier=None):
        transport = FakeCayuTransport(response)
        runtime = CayuRuntimeAdapter(transport)
        adapter = CayuReconciliationAdapter(
            self.governance, self.budget, runtime,
            evidence_verifier=verifier or self.verifier,
        )
        return adapter, transport

    def test_terminal_execution_is_correlated_verified_and_atomically_settled(self):
        adapter, transport = self.adapter({
            "id": "cayu-task-existing", "status": "completed",
            "result": {"opaque": "runtime-result"},
        })
        result = adapter.reconcile(self.intent.intent_id, worker_id="reconciler")
        self.assertEqual(result.outcome, "RECONCILED")
        self.assertEqual(result.observed_status, "SUCCEEDED")
        self.assertEqual(result.reservation.actual_tokens, 321)
        self.assertEqual(self.governance.get_intent(self.intent.intent_id).state, "SUCCEEDED")
        self.assertEqual(transport.inspected, ["cayu-task-existing"])

    def test_nonterminal_execution_is_deferred_without_settling_budget(self):
        adapter, _ = self.adapter({"id": "cayu-task-existing", "status": "running"})
        result = adapter.reconcile(self.intent.intent_id, worker_id="reconciler")
        self.assertEqual(result.outcome, "DEFERRED")
        self.assertEqual(self.budget.get(self.intent.intent_id).state, "UNKNOWN")
        self.assertEqual(self.governance.get_intent(self.intent.intent_id).state, "RECONCILING")

    def test_mismatched_remote_identity_is_rejected(self):
        adapter, _ = self.adapter({"id": "different-task", "status": "completed"})
        with self.assertRaises(ConflictError):
            adapter.reconcile(self.intent.intent_id, worker_id="reconciler")
        self.assertEqual(self.budget.get(self.intent.intent_id).state, "UNKNOWN")

    def test_missing_usage_evidence_does_not_settle(self):
        def no_usage(_raw):
            return VerifiedExecutionEvidence(
                actual_tokens=None, actual_cost_microunits=123,
                usage_digest=digest("usage"), evidence_digest=digest("terminal"),
            )
        adapter, _ = self.adapter({"id": "cayu-task-existing", "status": "completed"}, no_usage)
        with self.assertRaises(ValidationError):
            adapter.reconcile(self.intent.intent_id, worker_id="reconciler")
        self.assertEqual(self.budget.get(self.intent.intent_id).state, "UNKNOWN")

    def test_verifier_must_return_sha256_digests(self):
        def bad_digest(_raw):
            return VerifiedExecutionEvidence(
                actual_tokens=1, actual_cost_microunits=1,
                usage_digest="not-a-digest", evidence_digest=digest("terminal"),
            )
        adapter, _ = self.adapter({"id": "cayu-task-existing", "status": "completed"}, bad_digest)
        with self.assertRaises(ValidationError):
            adapter.reconcile(self.intent.intent_id, worker_id="reconciler")
        self.assertEqual(self.budget.get(self.intent.intent_id).state, "UNKNOWN")

    def test_reconciliation_never_calls_submit(self):
        adapter, transport = self.adapter({"id": "cayu-task-existing", "status": "failed"})
        adapter.reconcile(self.intent.intent_id, worker_id="reconciler")
        self.assertEqual(transport.inspected, ["cayu-task-existing"])


if __name__ == "__main__":
    unittest.main()
