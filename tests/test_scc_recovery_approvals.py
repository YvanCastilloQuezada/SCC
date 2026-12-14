from __future__ import annotations

import tempfile
import unittest
from dataclasses import replace
from unittest.mock import patch
from datetime import datetime, timedelta, timezone
from pathlib import Path

from scc_core.errors import AuthorizationError, ConflictError, ValidationError
from scc_core.execution_governance import ExecutionGovernanceStore
from scc_core.recovery import RecoveryAssessment
from scc_core.recovery_approvals import RecoveryApprovalStore
from scc_core.recovery_orchestrator import RecoveryOrchestrator, RecoveryPlan
from scc_core.recovery import RecoveryManager


def make_plan(ids=("intent-a", "intent-b")):
    assessments = tuple(
        RecoveryAssessment(
            intent_id=item, intent_state="UNKNOWN", budget_state="UNKNOWN",
            classification="READY_FOR_RECONCILIATION",
            recommended_action="RECONCILE", runtime_name="cayu",
            runtime_execution_id=f"task-{item}", claim_owner=None,
            claim_expires_at=None,
        )
        for item in ids
    )
    return RecoveryPlan(
        discovered=len(ids), eligible=len(ids), blocked=0,
        eligible_intent_ids=tuple(ids), assessments=assessments,
        counts={"READY_FOR_RECONCILIATION": len(ids)},
    )


class RecoveryApprovalStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.database = Path(self.temp.name) / "scc.sqlite3"
        self.governance = ExecutionGovernanceStore(self.database)
        self.store = RecoveryApprovalStore(self.governance)
        self.plan = make_plan()
        self.expiry = (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat()

    def tearDown(self):
        self.temp.cleanup()

    def create(self, ids=("intent-a",)):
        return self.store.create(
            self.plan, approved_intent_ids=ids, approver_id="operator-1",
            reason="Approved after reviewing recovery evidence",
            expires_at=self.expiry,
        )

    def test_persists_exact_scope_and_consumes_once(self):
        approval = self.create(("intent-b",))
        restored = self.store.get(approval.approval_id)
        self.assertEqual(restored.approved_intent_ids, ("intent-b",))
        self.assertEqual(restored.state, "ACTIVE")
        consumed = self.store.consume(approval.approval_id, plan=self.plan)
        self.assertEqual(consumed.state, "CONSUMED")
        self.assertEqual(consumed.approved_intent_ids, ("intent-b",))
        with self.assertRaises(ConflictError):
            self.store.consume(approval.approval_id, plan=self.plan)

    def test_rejects_ids_outside_plan_and_duplicate_ids(self):
        with self.assertRaises(AuthorizationError):
            self.create(("outside",))
        with self.assertRaises(ValidationError):
            self.create(("intent-a", "intent-a"))

    def test_rejects_plan_snapshot_change(self):
        approval = self.create()
        changed = make_plan(("intent-a", "intent-c"))
        with self.assertRaises(AuthorizationError):
            self.store.consume(approval.approval_id, plan=changed)
        self.assertEqual(self.store.get(approval.approval_id).state, "ACTIVE")

    def test_expired_approval_cannot_be_consumed(self):
        approval = self.create()
        future = datetime.now(timezone.utc) + timedelta(hours=25)
        with patch("scc_core.recovery_approvals._now", return_value=future):
            with self.assertRaises(AuthorizationError):
                self.store.consume(approval.approval_id, plan=self.plan)

    def test_revoked_approval_cannot_be_consumed(self):
        approval = self.create()
        revoked = self.store.revoke(
            approval.approval_id, actor_id="operator-2", reason="Incident review"
        )
        self.assertEqual(revoked.state, "REVOKED")
        with self.assertRaises(ConflictError):
            self.store.consume(approval.approval_id, plan=self.plan)


    def test_orchestrator_consumes_persisted_approval_before_worker_handoff(self):
        class Intent:
            intent_id = "intent-a"
            state = "UNKNOWN"
            runtime_name = "cayu"
            runtime_execution_id = "task-intent-a"
            claim_owner = None
            claim_expires_at = None

        class Governance:
            def get_intent(self, intent_id):
                return Intent()

        class Budget:
            def get(self, intent_id):
                class Reservation:
                    state = "UNKNOWN"
                return Reservation()

        class Worker:
            max_batch_size = 10
            def __init__(self):
                self.calls = []
            def run_batch(self, ids):
                self.calls.append(tuple(ids))
                return "processed"

        orchestrator = RecoveryOrchestrator(
            RecoveryManager(Governance(), Budget(), max_batch_size=10),
            max_batch_size=10,
        )
        approval = self.create(("intent-a",))
        worker = Worker()
        result = orchestrator.execute_with_approval(
            self.plan, approval_id=approval.approval_id,
            approval_store=self.store, worker=worker,
        )
        self.assertEqual(worker.calls, [("intent-a",)])
        self.assertEqual(result.revalidated, 1)
        self.assertEqual(self.store.get(approval.approval_id).state, "CONSUMED")
        with self.assertRaises(ConflictError):
            orchestrator.execute_with_approval(
                self.plan, approval_id=approval.approval_id,
                approval_store=self.store, worker=worker,
            )
        self.assertEqual(len(worker.calls), 1)

    def test_rejects_runtime_identity_change_even_when_classification_is_same(self):
        approval = self.create()
        original = self.plan.assessments[0]
        changed_assessment = replace(
            original, runtime_execution_id="different-runtime-task"
        )
        changed = replace(
            self.plan,
            assessments=(changed_assessment,) + self.plan.assessments[1:],
        )
        with self.assertRaises(AuthorizationError):
            self.store.consume(approval.approval_id, plan=changed)
        self.assertEqual(self.store.get(approval.approval_id).state, "ACTIVE")

    def test_invalid_worker_does_not_consume_approval(self):
        class Intent:
            intent_id = "intent-a"
            state = "UNKNOWN"
            runtime_name = "cayu"
            runtime_execution_id = "task-intent-a"
            claim_owner = None
            claim_expires_at = None

        class Governance:
            def get_intent(self, intent_id):
                return Intent()

        class Budget:
            def get(self, intent_id):
                class Reservation:
                    state = "UNKNOWN"
                return Reservation()

        orchestrator = RecoveryOrchestrator(
            RecoveryManager(Governance(), Budget(), max_batch_size=10),
            max_batch_size=10,
        )
        approval = self.create(("intent-a",))
        with self.assertRaises(ValidationError):
            orchestrator.execute_with_approval(
                self.plan, approval_id=approval.approval_id,
                approval_store=self.store, worker=object(),
            )
        self.assertEqual(self.store.get(approval.approval_id).state, "ACTIVE")

    def test_approval_scope_is_immutable(self):
        approval = self.create()
        with self.governance._connect() as conn:
            with self.assertRaisesRegex(Exception, "immutable"):
                conn.execute(
                    "UPDATE recovery_approvals SET reason='tampered' WHERE approval_id=?",
                    (approval.approval_id,),
                )
            with self.assertRaisesRegex(Exception, "immutable"):
                conn.execute(
                    "DELETE FROM recovery_approvals WHERE approval_id=?",
                    (approval.approval_id,),
                )

    def test_execution_request_is_audited_with_authenticated_executor(self):
        approval = self.create()
        self.store.record_execution_request(
            approval.approval_id, executor_id="operator-9"
        )
        with self.governance._connect() as conn:
            row = conn.execute(
                """SELECT event_type,payload_json FROM governance_events
                   WHERE aggregate_id=? AND event_type='recovery.execution_requested'""",
                (approval.approval_id,),
            ).fetchone()
        self.assertIsNotNone(row)
        import json
        payload = json.loads(row["payload_json"])
        self.assertEqual(payload["executor_id"], "operator-9")
        self.assertEqual(payload["approved_intent_ids"], ["intent-a"])

    def test_execution_request_rejects_non_active_approval(self):
        approval = self.create()
        self.store.consume(approval.approval_id, plan=self.plan)
        with self.assertRaises(ConflictError):
            self.store.record_execution_request(
                approval.approval_id, executor_id="operator-9"
            )

    def test_approval_events_are_append_only(self):
        approval = self.create()
        with self.governance._connect() as conn:
            with self.assertRaisesRegex(Exception, "append-only"):
                conn.execute(
                    "UPDATE governance_events SET event_type='tampered' "
                    "WHERE aggregate_id=?",
                    (approval.approval_id,),
                )


if __name__ == "__main__":
    unittest.main()
