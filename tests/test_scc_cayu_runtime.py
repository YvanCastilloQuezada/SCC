from __future__ import annotations

import unittest

from scc_core.errors import RuntimeUnavailableError, ValidationError
from scc_core.models import OperationRequest
from scc_core.runtime import CayuRuntimeAdapter
from scc_core.store import SQLiteStore


class FakeNativeTransport:
    def __init__(self, submit_result=None, inspect_result=None):
        self.submit_result = submit_result or {
            "runtime_execution_id": "cayu-task-001",
            "status": "pending",
        }
        self.inspect_result = inspect_result or {
            "id": "cayu-task-001",
            "status": "running",
        }
        self.submitted = []

    def submit_task(self, payload):
        self.submitted.append(payload)
        return self.submit_result

    def inspect_task(self, runtime_execution_id):
        assert runtime_execution_id == "cayu-task-001"
        return self.inspect_result


class CayuRuntimeAdapterTests(unittest.TestCase):
    def setUp(self):
        payload = {"objective": "test execution"}
        self.request = OperationRequest(
            operation_id="op-stable-001",
            idempotency_key="key-001",
            project_id="project-001",
            task_id="task-001",
            actor_id="principal-001",
            action="opportunity.evaluate",
            payload=payload,
            payload_digest=SQLiteStore.digest_payload({
                "project_id": "project-001",
                "task_id": "task-001",
                "actor_id": "principal-001",
                "action": "opportunity.evaluate",
                "payload": payload,
            }),
            created_at="",
        )

    def test_native_submission_maps_status_and_preserves_identity(self):
        transport = FakeNativeTransport()
        adapter = CayuRuntimeAdapter(transport)

        result = adapter.submit(self.request)

        self.assertEqual(result.runtime_name, "cayu")
        self.assertEqual(result.runtime_execution_id, "cayu-task-001")
        self.assertEqual(result.status, "QUEUED")
        self.assertEqual(transport.submitted[0]["operation_id"], "op-stable-001")
        self.assertEqual(transport.submitted[0]["payload_digest"], self.request.payload_digest)

    def test_inspection_maps_native_status(self):
        adapter = CayuRuntimeAdapter(FakeNativeTransport())

        result = adapter.inspect("cayu-task-001")

        self.assertEqual(result["scc_status"], "RUNNING")

    def test_unknown_native_status_fails_closed_to_unknown(self):
        transport = FakeNativeTransport(
            submit_result={"runtime_execution_id": "cayu-task-001", "status": "needs_attention"}
        )

        result = CayuRuntimeAdapter(transport).submit(self.request)

        self.assertEqual(result.status, "UNKNOWN")

    def test_missing_transport_does_not_attempt_execution(self):
        with self.assertRaises(RuntimeUnavailableError):
            CayuRuntimeAdapter().submit(self.request)

    def test_invalid_execution_identity_is_rejected(self):
        with self.assertRaises(ValidationError):
            CayuRuntimeAdapter(FakeNativeTransport()).inspect("  ")

    def test_missing_native_task_identity_is_rejected(self):
        transport = FakeNativeTransport(submit_result={"status": "pending"})
        with self.assertRaises(RuntimeUnavailableError):
            CayuRuntimeAdapter(transport).submit(self.request)


if __name__ == "__main__":
    unittest.main()
