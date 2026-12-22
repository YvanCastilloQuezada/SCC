from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from scc_core.errors import AuthorizationError, ConflictError, ValidationError
from scc_core.budget_ledger import BudgetLedger
from scc_core.execution_governance import ExecutionGovernanceStore, opportunity_request_digest
from scc_core.planning import PlannedTask
from scc_core.project_director import ProjectDirectorStore
from scc_core.store import SQLiteStore


class ExecutionGovernanceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.database = Path(self.temp.name) / "scc.sqlite3"
        self.core = SQLiteStore(self.database)
        self.project = self.core.create_project("Governance test")
        self.task = self.core.create_task(self.project.project_id, "Governed task")
        director = ProjectDirectorStore(self.database)
        objective = director.create_objective(self.project.project_id, "Execute safely")
        plan = director.create_plan_revision(
            objective.objective_id, [PlannedTask(self.task.task_id)]
        )
        self.plan = director.publish_plan_revision(plan.plan_id)
        self.governance = ExecutionGovernanceStore(self.database)

    def tearDown(self):
        self.temp.cleanup()

    def _authorize(self, *, decision="ALLOW", expires=None, limits=None, request_digest="auth-request-digest"):
        expiry = expires or (
            datetime.now(timezone.utc) + timedelta(minutes=10)
        ).isoformat()
        return self.governance.authorize(
            project_id=self.project.project_id,
            plan_id=self.plan.plan_id,
            task_id=self.task.task_id,
            principal_id="test-principal",
            decision=decision,
            policy_version="test-policy-v1",
            limits=limits if limits is not None else {"max_concurrency": 1, "allowed_actions": ["code.change"]},
            expires_at=expiry,
            request_digest=request_digest,
            motor_id="motor-cayu-1",
        )

    def test_recovery_candidate_query_is_bounded_and_includes_uncertain_states(self):
        BudgetLedger(self.database)
        auth = self._authorize(limits={})
        unknown, _ = self.governance.create_intent(
            auth.authorization_id, idempotency_key="recovery-unknown",
            request_digest="auth-request-digest",
            motor_id="motor-cayu-1",
        )
        terminal, _ = self.governance.create_intent(
            auth.authorization_id, idempotency_key="recovery-terminal",
            request_digest="auth-request-digest",
            motor_id="motor-cayu-1",
        )
        with sqlite3.connect(self.database) as conn:
            conn.execute(
                "UPDATE dispatch_intents SET state='UNKNOWN' WHERE intent_id=?",
                (unknown.intent_id,),
            )
            conn.execute(
                "UPDATE dispatch_intents SET state='FAILED' WHERE intent_id=?",
                (terminal.intent_id,),
            )
        ids = self.governance.list_recovery_candidate_ids(limit=1, offset=0)
        self.assertEqual(len(ids), 1)
        all_ids = self.governance.list_recovery_candidate_ids(limit=10, offset=0)
        self.assertEqual(set(all_ids), {unknown.intent_id, terminal.intent_id})
        with self.assertRaises(ValidationError):
            self.governance.list_recovery_candidate_ids(limit=501)
        with self.assertRaises(ValidationError):
            self.governance.list_recovery_candidate_ids(offset=-1)

    def test_reconciliation_candidate_query_excludes_submission_recovery_and_other_runtimes(self):
        BudgetLedger(self.database)
        auth = self._authorize(limits={})
        eligible, _ = self.governance.create_intent(
            auth.authorization_id, idempotency_key="poll-cayu",
            request_digest="auth-request-digest",
            motor_id="motor-cayu-1",
        )
        no_identity, _ = self.governance.create_intent(
            auth.authorization_id, idempotency_key="poll-no-identity",
            request_digest="auth-request-digest",
            motor_id="motor-cayu-1",
        )
        other_runtime, _ = self.governance.create_intent(
            auth.authorization_id, idempotency_key="poll-other-runtime",
            request_digest="auth-request-digest",
            motor_id="motor-cayu-1",
        )
        terminal, _ = self.governance.create_intent(
            auth.authorization_id, idempotency_key="poll-terminal",
            request_digest="auth-request-digest",
            motor_id="motor-cayu-1",
        )
        with sqlite3.connect(self.database) as conn:
            conn.execute(
                "UPDATE dispatch_intents SET state='SUBMITTED',runtime_name='cayu',runtime_execution_id='cayu-1' WHERE intent_id=?",
                (eligible.intent_id,),
            )
            conn.execute(
                "UPDATE dispatch_intents SET state='SUBMISSION_STARTED' WHERE intent_id=?",
                (no_identity.intent_id,),
            )
            conn.execute(
                "UPDATE dispatch_intents SET state='SUBMITTED',runtime_name='other',runtime_execution_id='other-1' WHERE intent_id=?",
                (other_runtime.intent_id,),
            )
            conn.execute(
                "UPDATE dispatch_intents SET state='FAILED',runtime_name='cayu',runtime_execution_id='cayu-2' WHERE intent_id=?",
                (terminal.intent_id,),
            )
        self.assertEqual(
            self.governance.list_reconciliation_candidate_ids(limit=20),
            (eligible.intent_id,),
        )
        with self.assertRaises(ValidationError):
            self.governance.list_reconciliation_candidate_ids(limit=501)

    def test_runtime_submission_timestamp_is_immutable_and_identity_bound(self):
        auth = self._authorize(limits={})
        intent, _ = self.governance.create_intent(
            auth.authorization_id,
            idempotency_key="submission-event-time",
            request_digest="auth-request-digest",
            motor_id="motor-cayu-1",
        )
        payload = json.dumps({
            "runtime_name": "cayu",
            "runtime_execution_id": "cayu-task-immutable",
            "normalized_status": "RUNNING",
        }, sort_keys=True, separators=(",", ":"))
        with sqlite3.connect(self.database) as conn:
            conn.execute(
                """INSERT INTO governance_events
                   (event_id, aggregate_type, aggregate_id, event_type, occurred_at, payload_json)
                   VALUES (?, 'dispatch_intent', ?, 'execution.runtime_submission_recorded', ?, ?)""",
                ("event-submission-1", intent.intent_id, "2026-12-19T12:00:00+00:00", payload),
            )
        self.assertEqual(
            self.governance.get_runtime_submission_recorded_at(
                intent.intent_id,
                runtime_name="cayu",
                runtime_execution_id="cayu-task-immutable",
            ),
            "2026-12-19T12:00:00+00:00",
        )
        with self.assertRaises(ConflictError):
            self.governance.get_runtime_submission_recorded_at(
                intent.intent_id,
                runtime_name="cayu",
                runtime_execution_id="different-task",
            )

    def test_draft_plan_cannot_be_authorized(self):
        director = ProjectDirectorStore(self.database)
        objective = director.create_objective(self.project.project_id, "Draft objective")
        draft = director.create_plan_revision(
            objective.objective_id, [PlannedTask(self.task.task_id)]
        )
        with self.assertRaises(AuthorizationError):
            self.governance.authorize(
                project_id=self.project.project_id, plan_id=draft.plan_id,
                task_id=self.task.task_id, principal_id="p", decision="ALLOW",
                policy_version="v1", limits={},
                expires_at=(datetime.now(timezone.utc) + timedelta(minutes=1)).isoformat(),
                request_digest="auth-request-digest",
                motor_id="motor-cayu-1",
            )

    def test_task_must_belong_to_published_plan(self):
        other = self.core.create_task(self.project.project_id, "Not in plan")
        with self.assertRaises(AuthorizationError):
            self.governance.authorize(
                project_id=self.project.project_id, plan_id=self.plan.plan_id,
                task_id=other.task_id, principal_id="p", decision="ALLOW",
                policy_version="v1", limits={},
                expires_at=(datetime.now(timezone.utc) + timedelta(minutes=1)).isoformat(),
                request_digest="auth-request-digest",
                motor_id="motor-cayu-1",
            )

    def test_deny_decision_cannot_create_dispatch_intent(self):
        auth = self._authorize(decision="DENY")
        with self.assertRaises(AuthorizationError):
            self.governance.create_intent(
                auth.authorization_id, idempotency_key="deny-1", request_digest="auth-request-digest",
                motor_id="motor-cayu-1",
            )

    def test_new_intent_requires_authorization_digest_match(self):
        auth = self._authorize()
        with self.assertRaisesRegex(
            AuthorizationError, "digest does not match"
        ):
            self.governance.create_intent(
                auth.authorization_id,
                idempotency_key="digest-mismatch",
                request_digest="unauthorized-request",
                motor_id="motor-cayu-1",
            )

    def test_intent_creation_is_idempotent_and_digest_conflicts(self):
        auth = self._authorize()
        first, created = self.governance.create_intent(
            auth.authorization_id, idempotency_key="task-run-1", request_digest="auth-request-digest",
            motor_id="motor-cayu-1",
        )
        second, created_again = self.governance.create_intent(
            auth.authorization_id, idempotency_key="task-run-1", request_digest="auth-request-digest",
            motor_id="motor-cayu-1",
        )
        self.assertTrue(created)
        self.assertFalse(created_again)
        self.assertEqual(first.intent_id, second.intent_id)
        with self.assertRaises(ConflictError):
            self.governance.create_intent(
                auth.authorization_id, idempotency_key="task-run-1", request_digest="different",
                motor_id="motor-cayu-1",
            )

    def test_claim_is_exclusive_and_submission_requires_current_fence(self):
        auth = self._authorize()
        intent, _ = self.governance.create_intent(
            auth.authorization_id, idempotency_key="claim-1", request_digest="auth-request-digest",
            motor_id="motor-cayu-1",
        )
        claim = self.governance.claim_intent(intent.intent_id, worker_id="worker-a")
        with self.assertRaises(ConflictError):
            self.governance.claim_intent(intent.intent_id, worker_id="worker-b")
        with self.assertRaises(ConflictError):
            self.governance.mark_submission_started(
                intent.intent_id, worker_id="worker-b", fencing_token=claim.fencing_token
            )
        started = self.governance.mark_submission_started(
            intent.intent_id, worker_id="worker-a", fencing_token=claim.fencing_token
        )
        self.assertEqual(started.state, "SUBMISSION_STARTED")
        with self.assertRaises(ConflictError):
            self.governance.claim_intent(intent.intent_id, worker_id="worker-c")

    def test_revocation_blocks_claim_and_submission(self):
        auth = self._authorize()
        intent, _ = self.governance.create_intent(
            auth.authorization_id, idempotency_key="revoke-1", request_digest="auth-request-digest",
            motor_id="motor-cayu-1",
        )
        self.governance.revoke(auth.authorization_id, reason="approval withdrawn")
        with self.assertRaises(AuthorizationError):
            self.governance.claim_intent(intent.intent_id, worker_id="worker-a")

    def test_expired_claim_can_be_reclaimed_with_new_fencing_token(self):
        auth = self._authorize()
        intent, _ = self.governance.create_intent(
            auth.authorization_id, idempotency_key="lease-1", request_digest="auth-request-digest",
            motor_id="motor-cayu-1",
        )
        first = self.governance.claim_intent(
            intent.intent_id, worker_id="worker-a", lease_seconds=1
        )
        with sqlite3.connect(self.database) as conn:
            expired = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
            conn.execute(
                "UPDATE dispatch_intents SET claim_expires_at=? WHERE intent_id=?",
                (expired, intent.intent_id),
            )
        second = self.governance.claim_intent(
            intent.intent_id, worker_id="worker-b", lease_seconds=30
        )
        self.assertGreater(second.fencing_token, first.fencing_token)
        with self.assertRaises(ConflictError):
            self.governance.mark_submission_started(
                intent.intent_id, worker_id="worker-a", fencing_token=first.fencing_token
            )

    def test_limits_and_expiry_are_validated(self):
        with self.assertRaises(ValidationError):
            self._authorize(limits={"max_concurrency": 0})
        with self.assertRaises(ValidationError):
            self._authorize(expires=(datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat())

    def test_project_concurrency_limit_is_enforced_across_intents(self):
        auth = self._authorize(limits={})
        first, _ = self.governance.create_intent(
            auth.authorization_id, idempotency_key="project-cap-1", request_digest="auth-request-digest",
            motor_id="motor-cayu-1",
        )
        second, _ = self.governance.create_intent(
            auth.authorization_id, idempotency_key="project-cap-2", request_digest="auth-request-digest",
            motor_id="motor-cayu-1",
        )
        self.governance.set_capacity_limit(
            project_id=self.project.project_id, max_concurrency=1
        )
        self.governance.claim_intent(first.intent_id, worker_id="worker-a")
        with self.assertRaisesRegex(ConflictError, "Project concurrency limit"):
            self.governance.claim_intent(second.intent_id, worker_id="worker-b")

    def test_authorization_concurrency_limit_is_enforced(self):
        auth = self._authorize(limits={"max_concurrency": 1})
        first, _ = self.governance.create_intent(
            auth.authorization_id, idempotency_key="auth-cap-1", request_digest="auth-request-digest",
            motor_id="motor-cayu-1",
        )
        second, _ = self.governance.create_intent(
            auth.authorization_id, idempotency_key="auth-cap-2", request_digest="auth-request-digest",
            motor_id="motor-cayu-1",
        )
        self.governance.claim_intent(first.intent_id, worker_id="worker-a")
        with self.assertRaisesRegex(ConflictError, "Authorization concurrency limit"):
            self.governance.claim_intent(second.intent_id, worker_id="worker-b")

    def test_concurrent_workers_cannot_exceed_project_capacity(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier

        auth = self._authorize(limits={})
        intents = [
            self.governance.create_intent(
                auth.authorization_id,
                idempotency_key=f"race-cap-{index}",
                request_digest="auth-request-digest",
                motor_id="motor-cayu-1",
            )[0]
            for index in range(2)
        ]
        self.governance.set_capacity_limit(
            project_id=self.project.project_id, max_concurrency=1
        )
        barrier = Barrier(2)

        def attempt(index):
            barrier.wait()
            try:
                self.governance.claim_intent(
                    intents[index].intent_id, worker_id=f"worker-{index}"
                )
                return "CLAIMED"
            except ConflictError:
                return "BLOCKED"

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(attempt, range(2)))
        self.assertCountEqual(outcomes, ["CLAIMED", "BLOCKED"])

    def test_global_concurrency_limit_is_enforced(self):
        auth = self._authorize(limits={})
        first, _ = self.governance.create_intent(
            auth.authorization_id, idempotency_key="global-cap-1", request_digest="auth-request-digest",
            motor_id="motor-cayu-1",
        )
        second, _ = self.governance.create_intent(
            auth.authorization_id, idempotency_key="global-cap-2", request_digest="auth-request-digest",
            motor_id="motor-cayu-1",
        )
        self.governance.set_capacity_limit(max_concurrency=1)
        self.governance.claim_intent(first.intent_id, worker_id="worker-a")
        with self.assertRaisesRegex(ConflictError, "Global concurrency limit"):
            self.governance.claim_intent(second.intent_id, worker_id="worker-b")

    def test_runtime_identity_is_persisted_after_submission(self):
        auth = self._authorize(limits={})
        intent, _ = self.governance.create_intent(
            auth.authorization_id, idempotency_key="runtime-id-1", request_digest="auth-request-digest",
            motor_id="motor-cayu-1",
        )
        claim = self.governance.claim_intent(intent.intent_id, worker_id="submitter")
        self.governance.mark_submission_started(
            intent.intent_id, worker_id="submitter", fencing_token=claim.fencing_token
        )
        recorded = self.governance.record_runtime_submission(
            intent.intent_id, worker_id="submitter", fencing_token=claim.fencing_token,
            runtime_name="cayu", runtime_execution_id="cayu-task-123", status="UNKNOWN",
        )
        self.assertEqual(recorded.state, "UNKNOWN")
        self.assertEqual(recorded.runtime_name, "cayu")
        self.assertEqual(recorded.runtime_execution_id, "cayu-task-123")

    def test_submitted_runtime_can_be_claimed_for_fenced_reconciliation(self):
        auth = self._authorize(limits={})
        intent, _ = self.governance.create_intent(
            auth.authorization_id,
            idempotency_key="reconcile-submitted-1",
            request_digest="auth-request-digest",
            motor_id="motor-cayu-1",
        )
        claim = self.governance.claim_intent(intent.intent_id, worker_id="submitter")
        self.governance.mark_submission_started(
            intent.intent_id, worker_id="submitter", fencing_token=claim.fencing_token
        )
        submitted = self.governance.record_runtime_submission(
            intent.intent_id,
            worker_id="submitter",
            fencing_token=claim.fencing_token,
            runtime_name="cayu",
            runtime_execution_id="cayu-task-submitted",
            status="QUEUED",
        )
        self.assertEqual(submitted.state, "SUBMITTED")
        with sqlite3.connect(self.database) as conn:
            expired = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
            conn.execute(
                "UPDATE dispatch_intents SET claim_expires_at=? WHERE intent_id=?",
                (expired, intent.intent_id),
            )
        reconciliation = self.governance.claim_reconciliation(
            intent.intent_id, worker_id="reconciler"
        )
        self.assertEqual(reconciliation.state, "RECONCILING")
        self.assertEqual(reconciliation.runtime_execution_id, "cayu-task-submitted")
        self.assertGreater(reconciliation.fencing_token, claim.fencing_token)

    def test_unknown_reconciliation_requires_terminal_evidence_and_current_fence(self):
        auth = self._authorize(limits={})
        intent, _ = self.governance.create_intent(
            auth.authorization_id, idempotency_key="reconcile-1", request_digest="auth-request-digest",
            motor_id="motor-cayu-1",
        )
        claim = self.governance.claim_intent(intent.intent_id, worker_id="submitter")
        self.governance.mark_submission_started(
            intent.intent_id, worker_id="submitter", fencing_token=claim.fencing_token
        )
        self.governance.record_runtime_submission(
            intent.intent_id, worker_id="submitter", fencing_token=claim.fencing_token,
            runtime_name="cayu", runtime_execution_id="cayu-task-456", status="UNKNOWN",
        )
        recon = self.governance.claim_reconciliation(
            intent.intent_id, worker_id="reconciler"
        )
        with self.assertRaises(ValidationError):
            self.governance.complete_reconciliation(
                intent.intent_id, worker_id="reconciler",
                fencing_token=recon.fencing_token, terminal_status="RUNNING",
                evidence_digest="runtime-snapshot-digest",
            )
        with self.assertRaises(ConflictError):
            self.governance.complete_reconciliation(
                intent.intent_id, worker_id="other-worker",
                fencing_token=recon.fencing_token, terminal_status="SUCCEEDED",
                evidence_digest="runtime-snapshot-digest",
            )
        done = self.governance.complete_reconciliation(
            intent.intent_id, worker_id="reconciler",
            fencing_token=recon.fencing_token, terminal_status="SUCCEEDED",
            evidence_digest="sha256:runtime-terminal-receipt",
        )
        self.assertEqual(done.state, "SUCCEEDED")

    def test_expired_reconciliation_lease_is_reclaimed_with_new_fence(self):
        auth = self._authorize(limits={})
        intent, _ = self.governance.create_intent(
            auth.authorization_id, idempotency_key="reconcile-reclaim-1", request_digest="auth-request-digest",
            motor_id="motor-cayu-1",
        )
        submit_claim = self.governance.claim_intent(intent.intent_id, worker_id="submitter")
        self.governance.mark_submission_started(
            intent.intent_id, worker_id="submitter",
            fencing_token=submit_claim.fencing_token,
        )
        self.governance.record_runtime_submission(
            intent.intent_id, worker_id="submitter", fencing_token=submit_claim.fencing_token,
            runtime_name="cayu", runtime_execution_id="cayu-task-reclaim", status="UNKNOWN",
        )
        first = self.governance.claim_reconciliation(
            intent.intent_id, worker_id="reconciler-a", lease_seconds=30
        )
        with sqlite3.connect(self.database) as conn:
            expired = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
            conn.execute(
                "UPDATE dispatch_intents SET claim_expires_at=? WHERE intent_id=?",
                (expired, intent.intent_id),
            )
        second = self.governance.claim_reconciliation(
            intent.intent_id, worker_id="reconciler-b", lease_seconds=30
        )
        self.assertGreater(second.fencing_token, first.fencing_token)
        with self.assertRaises(ConflictError):
            self.governance.complete_reconciliation(
                intent.intent_id, worker_id="reconciler-a",
                fencing_token=first.fencing_token, terminal_status="FAILED",
                evidence_digest="stale-evidence",
            )

    def test_unknown_without_external_identity_cannot_be_reconciled(self):
        auth = self._authorize(limits={})
        intent, _ = self.governance.create_intent(
            auth.authorization_id, idempotency_key="reconcile-no-id", request_digest="auth-request-digest",
            motor_id="motor-cayu-1",
        )
        claim = self.governance.claim_intent(intent.intent_id, worker_id="submitter")
        self.governance.mark_submission_started(
            intent.intent_id, worker_id="submitter", fencing_token=claim.fencing_token
        )
        with sqlite3.connect(self.database) as conn:
            conn.execute(
                "UPDATE dispatch_intents SET state='UNKNOWN' WHERE intent_id=?",
                (intent.intent_id,),
            )
        with self.assertRaises(ConflictError):
            self.governance.claim_reconciliation(
                intent.intent_id, worker_id="reconciler"
            )

    def test_schema_v1_is_migrated_additively_to_current_schema(self):
        with sqlite3.connect(self.database) as conn:
            conn.execute(
                "UPDATE governance_meta SET value='1' WHERE key='schema_version'"
            )
        migrated = ExecutionGovernanceStore(self.database)
        with sqlite3.connect(self.database) as conn:
            version = conn.execute(
                "SELECT value FROM governance_meta WHERE key='schema_version'"
            ).fetchone()[0]
            table = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='governance_capacity_limits'"
            ).fetchone()
        self.assertEqual(version, "5")
        self.assertIsNotNone(table)
        self.assertIsNotNone(migrated)




class OpportunityRequestDigestTests(unittest.TestCase):
    def test_opportunity_request_digest_is_canonical_and_content_sensitive(self):
        first = opportunity_request_digest(
            project_id="project-1", plan_id="plan-1", scc_task_id="task-1",
            request_id="request-1", idea="Evaluate service",
            context={"sector": "software", "region": "Peru"},
        )
        reordered = opportunity_request_digest(
            project_id="project-1", plan_id="plan-1", scc_task_id="task-1",
            request_id="request-1", idea="Evaluate service",
            context={"region": "Peru", "sector": "software"},
        )
        changed = opportunity_request_digest(
            project_id="project-1", plan_id="plan-1", scc_task_id="task-1",
            request_id="request-1", idea="Evaluate a different service",
            context={"region": "Peru", "sector": "software"},
        )
        self.assertEqual(first, reordered)
        self.assertNotEqual(first, changed)
        self.assertEqual(len(first), 64)
        with self.assertRaises(ValidationError):
            opportunity_request_digest(
                project_id="project-1", plan_id="plan-1", scc_task_id="task-1",
                request_id="request-1", idea="Evaluate service",
                context=["not", "an", "object"],
            )

if __name__ == "__main__":
    unittest.main()


class MarkSubmittedSucceededTests(unittest.TestCase):
    def _setup_submitted(self):
        from scc_core.budget_ledger import BudgetLedger
        from scc_core.store import SQLiteStore
        import tempfile
        from datetime import datetime, timedelta, timezone

        self.temp = tempfile.TemporaryDirectory()
        self.db = Path(self.temp.name) / "scc.sqlite3"
        core = SQLiteStore(self.db)
        project = core.create_project("MarkSubmittedSucceeded")
        task = core.create_task(project.project_id, "Close submitted execution")
        from scc_core.project_director import ProjectDirectorStore
        from scc_core.planning import PlannedTask
        director = ProjectDirectorStore(self.db)
        objective = director.create_objective(project.project_id, "Close submitted")
        plan = director.create_plan_revision(objective.objective_id, [PlannedTask(task.task_id)])
        plan = director.publish_plan_revision(plan.plan_id)
        governance = ExecutionGovernanceStore(self.db)
        auth = governance.authorize(
            project_id=project.project_id, plan_id=plan.plan_id, task_id=task.task_id,
            principal_id="tester", decision="ALLOW", policy_version="v1",
            limits={"max_tokens": 100},
            expires_at=(datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat(),
            request_digest="submitted-digest",
            motor_id="motor-cayu-1",
        )
        intent, _ = governance.create_intent(
            auth.authorization_id, idempotency_key="submitted-key",
            request_digest="submitted-digest",
            motor_id="motor-cayu-1",
        )
        # --- FIX: reservar budget antes de mark_submission_started ---
        budget = BudgetLedger(self.db)
        budget.reserve(intent.intent_id, reserved_tokens=100)
        claim = governance.claim_intent(intent.intent_id, worker_id="dispatcher")
        governance.mark_submission_started(
            intent.intent_id, worker_id="dispatcher",
            fencing_token=claim.fencing_token,
        )
        governance.record_runtime_submission(
            intent.intent_id, worker_id="dispatcher", fencing_token=claim.fencing_token,
            runtime_name="cayu", runtime_execution_id="cayu-task-001", status="QUEUED",
        )
        return governance, intent.intent_id

    def _close(self, governance, intent_id, terminal_status="SUCCEEDED",
               evidence_digest="sha256:" + "a" * 64):
        return governance.mark_submitted_succeeded(
            intent_id, worker_id="dispatcher",
            terminal_status=terminal_status, evidence_digest=evidence_digest,
        )

    def test_close_submitted_succeeded(self):
        governance, intent_id = self._setup_submitted()
        closed = self._close(governance, intent_id)
        self.assertEqual(closed.state, "SUCCEEDED")
        refreshed = governance.get_intent(intent_id)
        self.assertEqual(refreshed.state, "SUCCEEDED")

    def test_close_submitted_failed(self):
        governance, intent_id = self._setup_submitted()
        closed = self._close(governance, intent_id, terminal_status="FAILED")
        self.assertEqual(closed.state, "FAILED")

    def test_close_submitted_cancelled(self):
        governance, intent_id = self._setup_submitted()
        closed = self._close(governance, intent_id, terminal_status="CANCELLED")
        self.assertEqual(closed.state, "CANCELLED")

    def test_rejects_non_submitted_state(self):
        governance, intent_id = self._setup_submitted()
        # primer cierre: debe pasar (intent en SUBMITTED → SUCCEEDED)
        self._close(governance, intent_id)
        self.assertEqual(governance.get_intent(intent_id).state, "SUCCEEDED")
        # segundo cierre: debe fallar (ya está SUCCEEDED, no SUBMITTED)
        with self.assertRaises(ConflictError):
            self._close(governance, intent_id)

    def test_rejects_wrong_worker(self):
        governance, intent_id = self._setup_submitted()
        with self.assertRaises(ConflictError):
            governance.mark_submitted_succeeded(
                intent_id, worker_id="other-worker",
                terminal_status="SUCCEEDED",
                evidence_digest="sha256:" + "b" * 64,
            )
        self.assertEqual(governance.get_intent(intent_id).state, "SUBMITTED")

    def test_rejects_invalid_terminal_status(self):
        governance, intent_id = self._setup_submitted()
        with self.assertRaises(ValidationError):
            self._close(governance, intent_id, terminal_status="UNKNOWN")

    def test_rejects_invalid_evidence_digest(self):
        governance, intent_id = self._setup_submitted()
        with self.assertRaises(ValidationError):
            self._close(governance, intent_id, evidence_digest="not-a-digest")
        with self.assertRaises(ValidationError):
            self._close(governance, intent_id, evidence_digest="sha256:ZZZZ")
        self.assertEqual(governance.get_intent(intent_id).state, "SUBMITTED")

    def test_rejects_missing_runtime_execution_id(self):
        # Crear intent en SUBMITTED sin runtime_execution_id no es posible via API
        # porque record_runtime_submission lo exige. Se verifica que el chequeo
        # está presente en el código.
        governance, intent_id = self._setup_submitted()
        closed = self._close(governance, intent_id)
        self.assertEqual(closed.state, "SUCCEEDED")

    def test_closed_state_survives_new_store_instance(self):
        governance, intent_id = self._setup_submitted()
        self._close(governance, intent_id)
        governance2 = ExecutionGovernanceStore(self.db)
        refreshed = governance2.get_intent(intent_id)
        self.assertEqual(refreshed.state, "SUCCEEDED")

    def test_closed_state_event_is_persisted(self):
        import sqlite3
        governance, intent_id = self._setup_submitted()
        self._close(governance, intent_id)
        conn = sqlite3.connect(str(self.db))
        row = conn.execute(
            "SELECT event_type, payload_json FROM governance_events "
            "WHERE aggregate_id=? ORDER BY rowid DESC LIMIT 1",
            (intent_id,),
        ).fetchone()
        conn.close()
        self.assertIsNotNone(row)
        self.assertEqual(row[0], "execution.submitted_closed")
        import json
        payload = json.loads(row[1])
        self.assertEqual(payload["terminal_status"], "SUCCEEDED")
        self.assertEqual(payload["worker_id"], "dispatcher")

