from __future__ import annotations

import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

from scc_core.budget_ledger import BudgetLedger
from scc_core.errors import ConflictError, ValidationError
from scc_core.execution_governance import ExecutionGovernanceStore
from scc_core.planning import PlannedTask
from scc_core.project_director import ProjectDirectorStore
from scc_core.store import SQLiteStore


class BudgetLedgerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.database = Path(self.temp.name) / "scc.sqlite3"
        core = SQLiteStore(self.database)
        project = core.create_project("Budget test")
        task = core.create_task(project.project_id, "Metered task")
        director = ProjectDirectorStore(self.database)
        objective = director.create_objective(project.project_id, "Budget safely")
        plan = director.create_plan_revision(objective.objective_id, [PlannedTask(task.task_id)])
        plan = director.publish_plan_revision(plan.plan_id)
        governance = ExecutionGovernanceStore(self.database)
        self.auth = governance.authorize(
            project_id=project.project_id, plan_id=plan.plan_id, task_id=task.task_id,
            principal_id="budget-test", decision="ALLOW", policy_version="v1",
            limits={"max_tokens": 1000, "max_cost_microunits": 5000},
            expires_at=(datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat(),
            request_digest="budget-run",
        )
        self.intent, _ = governance.create_intent(
            self.auth.authorization_id, idempotency_key="budget-1", request_digest="budget-run"
        )
        self.ledger = BudgetLedger(self.database)

    def tearDown(self):
        self.temp.cleanup()

    def test_reservation_is_idempotent_and_conflicting_amount_is_rejected(self):
        first, created = self.ledger.reserve(
            self.intent.intent_id, reserved_tokens=600, reserved_cost_microunits=3000
        )
        again, created_again = self.ledger.reserve(
            self.intent.intent_id, reserved_tokens=600, reserved_cost_microunits=3000
        )
        self.assertTrue(created)
        self.assertFalse(created_again)
        self.assertEqual(first.reservation_id, again.reservation_id)
        with self.assertRaises(ConflictError):
            self.ledger.reserve(self.intent.intent_id, reserved_tokens=500)

    def test_submission_is_blocked_until_all_budget_dimensions_are_reserved(self):
        governance = ExecutionGovernanceStore(self.database)
        claim = governance.claim_intent(self.intent.intent_id, worker_id="budget-guard")
        with self.assertRaises(ConflictError):
            governance.mark_submission_started(
                self.intent.intent_id, worker_id="budget-guard",
                fencing_token=claim.fencing_token,
            )

        self.ledger.reserve(
            self.intent.intent_id, reserved_tokens=500, reserved_cost_microunits=2500
        )
        started = governance.mark_submission_started(
            self.intent.intent_id, worker_id="budget-guard",
            fencing_token=claim.fencing_token,
        )
        self.assertEqual(started.state, "SUBMISSION_STARTED")

    def test_exact_reservation_retry_survives_intent_progression(self):
        first, created = self.ledger.reserve(
            self.intent.intent_id, reserved_tokens=600, reserved_cost_microunits=3000
        )
        governance = ExecutionGovernanceStore(self.database)
        claim = governance.claim_intent(self.intent.intent_id, worker_id="budget-worker")
        governance.mark_submission_started(
            self.intent.intent_id, worker_id="budget-worker",
            fencing_token=claim.fencing_token,
        )
        repeated, created_again = self.ledger.reserve(
            self.intent.intent_id, reserved_tokens=600, reserved_cost_microunits=3000
        )
        self.assertTrue(created)
        self.assertFalse(created_again)
        self.assertEqual(repeated.reservation_id, first.reservation_id)

    def test_concurrent_reservations_cannot_exceed_authorization_budget(self):
        second, _ = ExecutionGovernanceStore(self.database).create_intent(
            self.auth.authorization_id, idempotency_key="budget-concurrent",
            request_digest="budget-run",
        )

        def reserve(intent_id):
            try:
                self.ledger.reserve(intent_id, reserved_tokens=600)
                return "reserved"
            except ConflictError:
                return "blocked"

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(reserve, [self.intent.intent_id, second.intent_id]))
        self.assertCountEqual(outcomes, ["reserved", "blocked"])

    def test_revoked_authorization_blocks_new_budget_reservation(self):
        governance = ExecutionGovernanceStore(self.database)
        governance.revoke(self.auth.authorization_id, reason="policy revoked")
        with self.assertRaises(ConflictError):
            self.ledger.reserve(self.intent.intent_id, reserved_tokens=100)

    def test_reservation_cannot_exceed_authorization_ceiling(self):
        with self.assertRaises(ConflictError):
            self.ledger.reserve(self.intent.intent_id, reserved_tokens=1001)

    def test_settlement_is_idempotent_and_records_actual_usage(self):
        self.ledger.reserve(self.intent.intent_id, reserved_tokens=600, reserved_cost_microunits=3000)
        settled = self.ledger.settle(
            self.intent.intent_id, actual_tokens=420,
            actual_cost_microunits=2100, usage_digest="provider-receipt-1",
        )
        self.assertEqual(settled.state, "SETTLED")
        self.assertEqual(settled.actual_tokens, 420)
        repeated = self.ledger.settle(
            self.intent.intent_id, actual_tokens=420,
            actual_cost_microunits=2100, usage_digest="provider-receipt-1",
        )
        self.assertEqual(repeated.reservation_id, settled.reservation_id)
        with self.assertRaises(ConflictError):
            self.ledger.settle(
                self.intent.intent_id, actual_tokens=421,
                actual_cost_microunits=2100, usage_digest="different",
            )

    def test_partial_settlement_cannot_release_an_unreported_dimension(self):
        self.ledger.reserve(self.intent.intent_id, reserved_tokens=600, reserved_cost_microunits=3000)
        with self.assertRaises(ValidationError):
            self.ledger.settle(
                self.intent.intent_id, actual_tokens=400,
                actual_cost_microunits=None, usage_digest="partial-receipt",
            )

    def test_unknown_usage_retains_reservation_and_blocks_settlement(self):
        self.ledger.reserve(self.intent.intent_id, reserved_tokens=600)
        unknown = self.ledger.mark_unknown(self.intent.intent_id, reason="runtime timeout")
        self.assertEqual(unknown.state, "UNKNOWN")
        with self.assertRaises(ConflictError):
            self.ledger.settle(
                self.intent.intent_id, actual_tokens=0, usage_digest="fabricated-zero"
            )

    def test_unknown_budget_reconciles_only_with_terminal_usage_evidence(self):
        self.ledger.reserve(
            self.intent.intent_id, reserved_tokens=600, reserved_cost_microunits=3000
        )
        self.ledger.mark_unknown(self.intent.intent_id, reason="submission response lost")
        with self.assertRaises(ValidationError):
            self.ledger.reconcile_unknown(
                self.intent.intent_id, terminal_status="RUNNING",
                actual_tokens=400, actual_cost_microunits=2000,
                usage_digest="usage-1", evidence_digest="evidence-1",
            )
        with self.assertRaises(ValidationError):
            self.ledger.reconcile_unknown(
                self.intent.intent_id, terminal_status="SUCCEEDED",
                actual_tokens=400, actual_cost_microunits=None,
                usage_digest="usage-1", evidence_digest="evidence-1",
            )
        settled = self.ledger.reconcile_unknown(
            self.intent.intent_id, terminal_status="SUCCEEDED",
            actual_tokens=400, actual_cost_microunits=2000,
            usage_digest="sha256:usage-receipt",
            evidence_digest="sha256:terminal-runtime-evidence",
        )
        self.assertEqual(settled.state, "SETTLED")
        self.assertEqual(settled.actual_tokens, 400)
        self.assertEqual(settled.actual_cost_microunits, 2000)

    def test_joint_reconciliation_atomically_closes_execution_and_budget(self):
        governance = ExecutionGovernanceStore(self.database)
        self.ledger.reserve(
            self.intent.intent_id, reserved_tokens=600, reserved_cost_microunits=3000
        )
        submit_claim = governance.claim_intent(
            self.intent.intent_id, worker_id="submitter"
        )
        governance.mark_submission_started(
            self.intent.intent_id, worker_id="submitter",
            fencing_token=submit_claim.fencing_token,
        )
        governance.record_runtime_submission(
            self.intent.intent_id, runtime_name="cayu",
            runtime_execution_id="cayu-task-atomic", status="UNKNOWN",
        )
        self.ledger.mark_unknown(
            self.intent.intent_id, reason="submission outcome uncertain"
        )
        reconcile_claim = governance.claim_reconciliation(
            self.intent.intent_id, worker_id="reconciler"
        )

        # A mismatched external identity must fail without changing either ledger.
        with self.assertRaises(ConflictError):
            self.ledger.reconcile_execution(
                self.intent.intent_id, worker_id="reconciler",
                fencing_token=reconcile_claim.fencing_token,
                runtime_name="cayu", runtime_execution_id="different-task",
                terminal_status="SUCCEEDED", actual_tokens=400,
                actual_cost_microunits=2000, usage_digest="usage-atomic",
                evidence_digest="evidence-atomic",
            )
        self.assertEqual(governance.get_intent(self.intent.intent_id).state, "RECONCILING")
        self.assertEqual(self.ledger.get(self.intent.intent_id).state, "UNKNOWN")

        settled = self.ledger.reconcile_execution(
            self.intent.intent_id, worker_id="reconciler",
            fencing_token=reconcile_claim.fencing_token,
            runtime_name="cayu", runtime_execution_id="cayu-task-atomic",
            terminal_status="SUCCEEDED", actual_tokens=400,
            actual_cost_microunits=2000, usage_digest="sha256:usage-atomic",
            evidence_digest="sha256:evidence-atomic",
        )
        self.assertEqual(settled.state, "SETTLED")
        self.assertEqual(governance.get_intent(self.intent.intent_id).state, "SUCCEEDED")

        # Exact retry is idempotent after the atomic commit.
        repeated = self.ledger.reconcile_execution(
            self.intent.intent_id, worker_id="reconciler",
            fencing_token=reconcile_claim.fencing_token,
            runtime_name="cayu", runtime_execution_id="cayu-task-atomic",
            terminal_status="SUCCEEDED", actual_tokens=400,
            actual_cost_microunits=2000, usage_digest="sha256:usage-atomic",
            evidence_digest="sha256:evidence-atomic",
        )
        self.assertEqual(repeated.reservation_id, settled.reservation_id)

    def test_joint_reconciliation_rolls_back_both_ledgers_if_budget_event_insert_fails(self):
        governance = ExecutionGovernanceStore(self.database)
        self.ledger.reserve(
            self.intent.intent_id, reserved_tokens=600, reserved_cost_microunits=3000
        )
        submit_claim = governance.claim_intent(self.intent.intent_id, worker_id="submitter")
        governance.mark_submission_started(
            self.intent.intent_id, worker_id="submitter",
            fencing_token=submit_claim.fencing_token,
        )
        governance.record_runtime_submission(
            self.intent.intent_id, runtime_name="cayu",
            runtime_execution_id="cayu-task-rollback", status="UNKNOWN",
        )
        self.ledger.mark_unknown(self.intent.intent_id, reason="awaiting evidence")
        claim = governance.claim_reconciliation(
            self.intent.intent_id, worker_id="reconciler"
        )
        with sqlite3.connect(self.database) as conn:
            conn.execute("""
                CREATE TRIGGER fail_joint_budget_event
                BEFORE INSERT ON budget_events
                WHEN NEW.event_type = 'budget.unknown_reconciled_atomically'
                BEGIN SELECT RAISE(ABORT, 'injected budget event failure'); END
            """)
        with self.assertRaisesRegex(sqlite3.IntegrityError, "injected budget event failure"):
            self.ledger.reconcile_execution(
                self.intent.intent_id, worker_id="reconciler",
                fencing_token=claim.fencing_token, runtime_name="cayu",
                runtime_execution_id="cayu-task-rollback",
                terminal_status="SUCCEEDED", actual_tokens=400,
                actual_cost_microunits=2000,
                usage_digest="sha256:usage-rollback",
                evidence_digest="sha256:evidence-rollback",
            )
        self.assertEqual(governance.get_intent(self.intent.intent_id).state, "RECONCILING")
        self.assertEqual(self.ledger.get(self.intent.intent_id).state, "UNKNOWN")
        with sqlite3.connect(self.database) as conn:
            event = conn.execute(
                "SELECT 1 FROM governance_events WHERE entity_id=? "
                "AND event_type='execution.reconciliation_and_budget_settled'",
                (self.intent.intent_id,),
            ).fetchone()
        self.assertIsNone(event)

    def test_budget_reservation_requires_at_least_one_dimension(self):
        with self.assertRaises(ValidationError):
            self.ledger.reserve(self.intent.intent_id)

    def test_negative_and_boolean_usage_are_rejected(self):
        with self.assertRaises(ValidationError):
            self.ledger.reserve(self.intent.intent_id, reserved_tokens=True)
        with self.assertRaises(ValidationError):
            self.ledger.settle(self.intent.intent_id, actual_tokens=-1, usage_digest="bad")

    def test_aggregate_reservations_cannot_exceed_authorization_budget(self):
        second, _ = ExecutionGovernanceStore(self.database).create_intent(
            self.auth.authorization_id, idempotency_key="budget-2", request_digest="budget-run"
        )
        self.ledger.reserve(self.intent.intent_id, reserved_tokens=700)
        with self.assertRaises(ConflictError):
            self.ledger.reserve(second.intent_id, reserved_tokens=400)

    def test_unknown_reservation_is_not_released_for_new_work(self):
        second, _ = ExecutionGovernanceStore(self.database).create_intent(
            self.auth.authorization_id, idempotency_key="budget-3", request_digest="budget-run"
        )
        self.ledger.reserve(self.intent.intent_id, reserved_tokens=800)
        self.ledger.mark_unknown(self.intent.intent_id, reason="lost response")
        with self.assertRaises(ConflictError):
            self.ledger.reserve(second.intent_id, reserved_tokens=300)


if __name__ == "__main__":
    unittest.main()
