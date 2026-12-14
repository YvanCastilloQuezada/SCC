from __future__ import annotations

import unittest
from itertools import count

from scc_core.errors import ConflictError, ValidationError
from scc_core.reconciliation import ReconciliationResult
from scc_core.reconciliation_worker import CayuReconciliationWorker


class FakeAdapter:
    def __init__(self, outcomes):
        self.outcomes = outcomes
        self.calls = []

    def reconcile(self, intent_id, *, worker_id, lease_seconds):
        self.calls.append((intent_id, worker_id, lease_seconds))
        outcome = self.outcomes[intent_id]
        if isinstance(outcome, Exception):
            raise outcome
        return ReconciliationResult(
            outcome, intent_id, "cayu", "runtime-" + intent_id,
            "RUNNING" if outcome == "DEFERRED" else "SUCCEEDED",
        )


class CayuReconciliationWorkerTests(unittest.TestCase):
    def test_batch_is_bounded_sequential_and_counts_outcomes(self):
        adapter = FakeAdapter({
            "a": "RECONCILED", "b": "DEFERRED",
            "c": ConflictError("claim unavailable"),
        })
        worker = CayuReconciliationWorker(
            adapter, worker_id="worker-1", lease_seconds=45, max_batch_size=3,
        )
        result = worker.run_batch(["a", "b", "c"])
        self.assertEqual((result.processed, result.reconciled, result.deferred, result.failed), (3, 1, 1, 1))
        self.assertEqual([call[0] for call in adapter.calls], ["a", "b", "c"])
        self.assertTrue(all(call[1:] == ("worker-1", 45) for call in adapter.calls))
        self.assertEqual(result.items[2].error_type, "ConflictError")

    def test_batch_limit_is_enforced_before_any_runtime_call(self):
        adapter = FakeAdapter({})
        worker = CayuReconciliationWorker(adapter, worker_id="worker", max_batch_size=1)
        with self.assertRaises(ValidationError):
            worker.run_batch(["a", "b"])
        self.assertEqual(adapter.calls, [])

    def test_oversized_or_unbounded_iterable_is_cut_off_before_work(self):
        adapter = FakeAdapter({})
        worker = CayuReconciliationWorker(adapter, worker_id="worker", max_batch_size=2)
        with self.assertRaises(ValidationError):
            worker.run_batch(count())
        self.assertEqual(adapter.calls, [])

    def test_duplicate_and_blank_ids_are_rejected_before_work(self):
        adapter = FakeAdapter({})
        worker = CayuReconciliationWorker(adapter, worker_id="worker")
        for ids in (["a", "a"], ["a", "  "], "single-id"):
            with self.subTest(ids=ids):
                with self.assertRaises(ValidationError):
                    worker.run_batch(ids)
        self.assertEqual(adapter.calls, [])

    def test_worker_configuration_is_strictly_bounded(self):
        adapter = FakeAdapter({})
        for kwargs in (
            {"worker_id": " "},
            {"worker_id": "worker", "lease_seconds": 0},
            {"worker_id": "worker", "lease_seconds": 3601},
            {"worker_id": "worker", "max_batch_size": 101},
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ValidationError):
                    CayuReconciliationWorker(adapter, **kwargs)

    def test_unexpected_programming_errors_are_not_swallowed(self):
        adapter = FakeAdapter({"a": RuntimeError("bug")})
        worker = CayuReconciliationWorker(adapter, worker_id="worker")
        with self.assertRaises(RuntimeError):
            worker.run_batch(["a"])


if __name__ == "__main__":
    unittest.main()
