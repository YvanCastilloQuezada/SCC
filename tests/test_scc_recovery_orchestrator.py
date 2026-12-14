from __future__ import annotations

import unittest
from dataclasses import dataclass

from scc_core.errors import NotFoundError, ValidationError
from scc_core.recovery import RecoveryManager
from scc_core.recovery_orchestrator import RecoveryOrchestrator


@dataclass
class Intent:
    intent_id: str
    state: str
    runtime_name: str | None = "cayu"
    runtime_execution_id: str | None = "task-1"
    claim_owner: str | None = None
    claim_expires_at: str | None = None


@dataclass
class Reservation:
    state: str


class Governance:
    def __init__(self, intents):
        self.intents = intents

    def list_recovery_candidate_ids(self, *, limit=20, offset=0):
        return tuple(self.intents)[offset:offset + limit]

    def get_intent(self, intent_id):
        return self.intents[intent_id]


class Budget:
    def __init__(self, reservations):
        self.reservations = reservations

    def get(self, intent_id):
        if intent_id not in self.reservations:
            raise NotFoundError("missing reservation")
        return self.reservations[intent_id]


class RecoveryOrchestratorTests(unittest.TestCase):
    def build(self, intents, reservations, limit=10):
        manager = RecoveryManager(
            Governance(intents), Budget(reservations), max_batch_size=limit,
        )
        return RecoveryOrchestrator(manager, max_batch_size=limit)

    def test_plan_selects_only_unknown_and_expired_fenced_reconciliation(self):
        from datetime import datetime, timedelta, timezone

        expired = (datetime.now(timezone.utc) - timedelta(minutes=2)).isoformat()
        orchestrator = self.build(
            {
                "unknown": Intent("unknown", "UNKNOWN"),
                "expired": Intent("expired", "RECONCILING", claim_expires_at=expired),
                "submitted": Intent("submitted", "SUBMITTED"),
                "uncertain": Intent("uncertain", "SUBMISSION_STARTED", None, None),
            },
            {
                "unknown": Reservation("UNKNOWN"),
                "expired": Reservation("UNKNOWN"),
                "submitted": Reservation("RESERVED"),
                "uncertain": Reservation("RESERVED"),
            },
        )
        plan = orchestrator.prepare()
        self.assertEqual(plan.discovered, 4)
        self.assertEqual(plan.eligible, 2)
        self.assertEqual(plan.blocked, 2)
        self.assertEqual(plan.eligible_intent_ids, ("unknown", "expired"))

    def test_plan_is_report_only_and_does_not_mutate_intents_or_budgets(self):
        intents = {"i1": Intent("i1", "UNKNOWN")}
        reservations = {"i1": Reservation("UNKNOWN")}
        orchestrator = self.build(intents, reservations)
        before = (intents["i1"].state, reservations["i1"].state)
        orchestrator.prepare()
        self.assertEqual(before, (intents["i1"].state, reservations["i1"].state))

    def test_empty_page_returns_empty_plan(self):
        plan = self.build({}, {}).prepare()
        self.assertEqual(plan.discovered, 0)
        self.assertEqual(plan.eligible_intent_ids, ())
        self.assertEqual(plan.counts, {})

    def test_pagination_is_forwarded_and_bounded(self):
        orchestrator = self.build(
            {
                "i1": Intent("i1", "UNKNOWN"),
                "i2": Intent("i2", "UNKNOWN"),
                "i3": Intent("i3", "UNKNOWN"),
            },
            {
                "i1": Reservation("UNKNOWN"),
                "i2": Reservation("UNKNOWN"),
                "i3": Reservation("UNKNOWN"),
            },
            limit=2,
        )
        plan = orchestrator.prepare(limit=1, offset=1)
        self.assertEqual(plan.eligible_intent_ids, ("i2",))

    def test_invalid_limit_and_offset_are_rejected(self):
        orchestrator = self.build({}, {}, limit=2)
        for kwargs in ({"limit": 0}, {"limit": 3}, {"limit": True}, {"offset": -1}, {"offset": True}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValidationError):
                orchestrator.prepare(**kwargs)

    def test_orchestrator_cannot_exceed_recovery_manager_limit(self):
        manager = RecoveryManager(Governance({}), Budget({}), max_batch_size=2)
        with self.assertRaises(ValidationError):
            RecoveryOrchestrator(manager, max_batch_size=3)


if __name__ == "__main__":
    unittest.main()
