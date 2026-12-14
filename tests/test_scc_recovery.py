from __future__ import annotations

import unittest
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from scc_core.errors import NotFoundError, ValidationError
from scc_core.recovery import RecoveryManager


@dataclass
class FakeIntent:
    intent_id: str
    state: str
    runtime_name: str | None = "cayu"
    runtime_execution_id: str | None = "task-1"
    claim_owner: str | None = None
    claim_expires_at: str | None = None


@dataclass
class FakeReservation:
    state: str


class FakeGovernance:
    def __init__(self, intents):
        self.intents = intents
    def get_intent(self, intent_id):
        return self.intents[intent_id]
    def list_recovery_candidate_ids(self, *, limit=20, offset=0):
        return tuple(self.intents)[offset:offset + limit]


class FakeBudget:
    def __init__(self, reservations):
        self.reservations = reservations
    def get(self, intent_id):
        if intent_id not in self.reservations:
            raise NotFoundError("missing")
        return self.reservations[intent_id]


class RecoveryManagerTests(unittest.TestCase):
    def manager(self, intents, reservations, limit=20):
        return RecoveryManager(
            FakeGovernance(intents), FakeBudget(reservations),
            max_batch_size=limit,
        )

    def test_unknown_with_correlated_unknown_budget_is_reconciliation_ready(self):
        manager = self.manager(
            {"i1": FakeIntent("i1", "UNKNOWN")},
            {"i1": FakeReservation("UNKNOWN")},
        )
        result = manager.assess(["i1"])
        item = result.assessments[0]
        self.assertEqual(item.classification, "READY_FOR_RECONCILIATION")
        self.assertEqual(item.recommended_action, "RUN_BOUNDED_RECONCILIATION")
        self.assertEqual(result.counts, {"READY_FOR_RECONCILIATION": 1})

    def test_submission_started_without_runtime_identity_requires_operator(self):
        manager = self.manager(
            {"i1": FakeIntent("i1", "SUBMISSION_STARTED", None, None)}, {}
        )
        item = manager.assess(["i1"]).assessments[0]
        self.assertEqual(item.classification, "SUBMISSION_OUTCOME_UNCERTAIN")
        self.assertIn("NO_AUTOMATIC_RESUBMISSION", item.recommended_action)

    def test_active_reconciliation_lease_is_not_reclaimed(self):
        expiry = (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat()
        manager = self.manager(
            {"i1": FakeIntent("i1", "RECONCILING", claim_expires_at=expiry)},
            {"i1": FakeReservation("UNKNOWN")},
        )
        item = manager.assess(["i1"]).assessments[0]
        self.assertEqual(item.classification, "RECONCILIATION_LEASE_ACTIVE")
        self.assertEqual(item.recommended_action, "WAIT_FOR_CURRENT_WORKER")

    def test_expired_reconciliation_lease_is_classified_as_fenced_reclaimable(self):
        expiry = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
        manager = self.manager(
            {"i1": FakeIntent("i1", "RECONCILING", claim_expires_at=expiry)},
            {"i1": FakeReservation("UNKNOWN")},
        )
        item = manager.assess(["i1"]).assessments[0]
        self.assertEqual(item.classification, "RECONCILIATION_LEASE_EXPIRED")
        self.assertEqual(
            item.recommended_action, "RECLAIMABLE_BY_FENCED_RECONCILIATION"
        )

    def test_terminal_intent_requires_settled_budget_to_be_closed(self):
        manager = self.manager(
            {"i1": FakeIntent("i1", "SUCCEEDED")},
            {"i1": FakeReservation("SETTLED")},
        )
        self.assertEqual(manager.assess(["i1"]).assessments[0].classification, "CLOSED")

    def test_terminal_intent_with_open_budget_is_flagged(self):
        manager = self.manager(
            {"i1": FakeIntent("i1", "FAILED")},
            {"i1": FakeReservation("UNKNOWN")},
        )
        self.assertEqual(
            manager.assess(["i1"]).assessments[0].classification,
            "INCONSISTENT_TERMINAL",
        )

    def test_missing_runtime_identity_blocks_unknown_reconciliation(self):
        manager = self.manager(
            {"i1": FakeIntent("i1", "UNKNOWN", None, None)},
            {"i1": FakeReservation("UNKNOWN")},
        )
        self.assertEqual(
            manager.assess(["i1"]).assessments[0].classification,
            "UNKNOWN_WITHOUT_RUNTIME_IDENTITY",
        )

    def test_batch_is_bounded_and_rejects_duplicates_before_reads(self):
        manager = self.manager({}, {}, limit=2)
        with self.assertRaises(ValidationError):
            manager.assess(["a", "b", "c"])
        with self.assertRaises(ValidationError):
            manager.assess(["a", "a"])

    def test_discover_uses_bounded_pagination_and_assesses_candidates(self):
        manager = self.manager(
            {
                "i1": FakeIntent("i1", "UNKNOWN"),
                "i2": FakeIntent("i2", "SUBMITTED"),
                "i3": FakeIntent("i3", "RECONCILING"),
            },
            {
                "i1": FakeReservation("UNKNOWN"),
                "i2": FakeReservation("RESERVED"),
                "i3": FakeReservation("UNKNOWN"),
            },
            limit=2,
        )
        first = manager.discover(limit=2, offset=0)
        second = manager.discover(limit=2, offset=2)
        self.assertEqual([item.intent_id for item in first.assessments], ["i1", "i2"])
        self.assertEqual([item.intent_id for item in second.assessments], ["i3"])
        self.assertEqual(first.processed, 2)
        self.assertEqual(second.processed, 1)

    def test_discover_rejects_unbounded_or_invalid_pagination(self):
        manager = self.manager({}, {}, limit=2)
        with self.assertRaises(ValidationError):
            manager.discover(limit=3)
        with self.assertRaises(ValidationError):
            manager.discover(limit=0)
        with self.assertRaises(ValidationError):
            manager.discover(offset=-1)

    def test_invalid_configuration_is_rejected(self):
        with self.assertRaises(ValidationError):
            self.manager({}, {}, limit=0)

    def test_assessment_is_read_only(self):
        intents = {"i1": FakeIntent("i1", "UNKNOWN")}
        reservations = {"i1": FakeReservation("UNKNOWN")}
        manager = self.manager(intents, reservations)
        before = (intents["i1"].state, reservations["i1"].state)
        manager.assess(["i1"])
        self.assertEqual(before, (intents["i1"].state, reservations["i1"].state))


if __name__ == "__main__":
    unittest.main()
