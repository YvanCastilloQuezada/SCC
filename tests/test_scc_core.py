from __future__ import annotations

import json
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from scc_core.errors import (
    AuthorizationError, ConflictError, InvalidTransitionError, RuntimeUnavailableError
)
from scc_core.models import OperationRequest, OperationStatus, new_id
from scc_core.runtime import CayuHTTPTransport, CayuRuntimeAdapter, RuntimeSubmission
from scc_core.service import SCCService
from scc_core.store import SQLiteStore


class AllowAuthorizer:
    def authorize(self, **_kwargs):
        return True


class FakeRuntime:
    runtime_name = "fake"

    def __init__(self, status="QUEUED"):
        self.status = status
        self.calls = 0

    def submit(self, request):
        self.calls += 1
        return RuntimeSubmission(self.runtime_name, "fake-exec-001", self.status)

    def inspect(self, runtime_execution_id):
        return {"runtime_execution_id": runtime_execution_id, "status": self.status}


class FailingRuntime(FakeRuntime):
    def submit(self, request):
        self.calls += 1
        raise TimeoutError("submission outcome uncertain")


class FakeHTTPResponse:
    def __init__(self, payload):
        self.payload = json.dumps(payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self, _limit):
        return self.payload


class SCCCoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = Path(self.temp.name) / "scc.sqlite3"
        self.store = SQLiteStore(self.db)
        self.project = self.store.create_project("test project")
        self.task = self.store.create_task(self.project.project_id, "test task")

    def tearDown(self):
        self.temp.cleanup()

    def request(self, key="key-1", payload=None):
        payload = payload or {"command": "pytest"}
        return OperationRequest(
            operation_id=new_id("op"), idempotency_key=key,
            project_id=self.project.project_id, task_id=self.task.task_id,
            actor_id="test-actor", action="run_tests", payload=payload,
            payload_digest=self.store.digest_payload({
                "project_id": self.project.project_id,
                "task_id": self.task.task_id,
                "actor_id": "test-actor",
                "action": "run_tests",
                "payload": payload,
            }), created_at="",
        )

    def test_bounded_queries_filter_and_order_domain_records(self):
        second = self.store.create_task(
            self.project.project_id, "urgent task", priority=90
        )
        operation, _ = self.store.create_operation(self.request())
        self.assertEqual(len(self.store.list_projects(limit=1)), 1)
        tasks = self.store.list_tasks(project_id=self.project.project_id, limit=10)
        self.assertEqual(tasks[0].task_id, second.task_id)
        self.assertEqual(
            self.store.list_operations(
                project_id=self.project.project_id, task_id=self.task.task_id
            )[0].operation_id,
            operation.operation_id,
        )

    def test_bounded_queries_reject_unbounded_or_negative_pages(self):
        from scc_core.errors import ValidationError
        with self.assertRaises(ValidationError):
            self.store.list_tasks(limit=501)
        with self.assertRaises(ValidationError):
            self.store.list_operations(offset=-1)

    def test_project_and_task_persist_after_new_store_instance(self):
        reopened = SQLiteStore(self.db)
        self.assertEqual(reopened.get_project(self.project.project_id), self.project)
        self.assertEqual(reopened.get_task(self.task.task_id), self.task)
        self.assertEqual(
            reopened.get_events("project", self.project.project_id)[0]["event_type"],
            "project.created",
        )

    def test_idempotent_operation_reuses_existing_record(self):
        request = self.request()
        first, created = self.store.create_operation(request)
        second, created_again = self.store.create_operation(request)
        self.assertTrue(created)
        self.assertFalse(created_again)
        self.assertEqual(first.operation_id, second.operation_id)

    def test_idempotency_key_payload_conflict(self):
        self.store.create_operation(self.request())
        with self.assertRaises(ConflictError):
            self.store.create_operation(self.request(payload={"command": "rm -rf"}))

    def test_illegal_terminal_transition_is_rejected(self):
        operation, _ = self.store.create_operation(self.request())
        self.store.transition_operation(operation.operation_id, OperationStatus.RUNNING)
        self.store.transition_operation(operation.operation_id, OperationStatus.SUCCEEDED)
        with self.assertRaises(InvalidTransitionError):
            self.store.transition_operation(operation.operation_id, OperationStatus.RUNNING)

    def test_authorization_denied_before_runtime_call(self):
        runtime = FakeRuntime()
        service = SCCService(self.store, runtime)
        with self.assertRaises(AuthorizationError):
            service.dispatch(
                project_id=self.project.project_id, task_id=self.task.task_id,
                actor_id="untrusted", action="run_tests", payload={},
                idempotency_key="dispatch-1",
            )
        self.assertEqual(runtime.calls, 0)
        denied = self.store.get_events("project", self.project.project_id)
        self.assertEqual(denied[-1]["event_type"], "security.authorization_denied")

    def test_authorized_dispatch_records_runtime_correlation(self):
        runtime = FakeRuntime()
        service = SCCService(self.store, runtime, AllowAuthorizer())
        operation = service.dispatch(
            project_id=self.project.project_id, task_id=self.task.task_id,
            actor_id="test-actor", action="run_tests", payload={"command": "pytest"},
            idempotency_key="dispatch-2",
        )
        self.assertEqual(operation.status, OperationStatus.QUEUED)
        self.assertEqual(operation.runtime_execution_id, "fake-exec-001")
        self.assertEqual(runtime.calls, 1)

    def test_repeated_dispatch_does_not_submit_twice(self):
        runtime = FakeRuntime()
        service = SCCService(self.store, runtime, AllowAuthorizer())
        kwargs = dict(
            project_id=self.project.project_id, task_id=self.task.task_id,
            actor_id="test-actor", action="run_tests",
            payload={"command": "pytest"}, idempotency_key="dispatch-repeat",
        )
        first = service.dispatch(**kwargs)
        second = service.dispatch(**kwargs)
        self.assertEqual(first.operation_id, second.operation_id)
        self.assertEqual(runtime.calls, 1)

    def test_uncertain_runtime_submit_is_persisted_as_unknown(self):
        runtime = FailingRuntime()
        service = SCCService(self.store, runtime, AllowAuthorizer())
        with self.assertRaises(TimeoutError):
            service.dispatch(
                project_id=self.project.project_id, task_id=self.task.task_id,
                actor_id="test-actor", action="run_tests", payload={"command": "pytest"},
                idempotency_key="dispatch-timeout",
            )
        events = self.store.get_events("operation", self.store.get_operation(
            self._find_operation_id("dispatch-timeout")
        ).operation_id)
        self.assertEqual(events[-1]["payload"]["to"], "UNKNOWN")

    def _find_operation_id(self, idempotency_key):
        # Query through the public repository API added below, not private SQL.
        return self.store.get_operation_by_idempotency_key(
            self.project.project_id, idempotency_key
        ).operation_id

    def test_cayu_http_transport_uses_declared_task_api_and_bearer_auth(self):
        responses = [
            FakeHTTPResponse({"task_types": [{"name": "scc.execute"}]}),
            FakeHTTPResponse({"task_id": "cayu-task-42"}),
            FakeHTTPResponse({"id": "cayu-task-42", "status": "pending"}),
        ]
        with patch("scc_core.runtime.urlopen", side_effect=responses) as mocked:
            transport = CayuHTTPTransport(
                base_url="http://127.0.0.1:8000",
                bearer_token="test-secret",
                task_type="scc.execute",
            )
            adapter = CayuRuntimeAdapter(transport)
            result = adapter.submit(self.request())

        self.assertEqual(result.runtime_execution_id, "cayu-task-42")
        self.assertEqual(result.status, "QUEUED")
        self.assertEqual(mocked.call_count, 3)
        requests = [entry.args[0] for entry in mocked.call_args_list]
        self.assertEqual(requests[0].full_url, "http://127.0.0.1:8000/api/task-types")
        self.assertEqual(requests[1].full_url, "http://127.0.0.1:8000/api/tasks")
        self.assertEqual(requests[2].full_url, "http://127.0.0.1:8000/api/tasks/cayu-task-42")
        self.assertEqual(requests[1].get_method(), "POST")
        self.assertEqual(requests[1].get_header("Authorization"), "Bearer test-secret")
        body = json.loads(requests[1].data.decode("utf-8"))
        self.assertEqual(body["type"], "scc.execute")
        self.assertIn("scc", body["input"])
        self.assertIn("request", body["input"])

    def test_cayu_statuses_are_normalized_without_guessing_unknown_states(self):
        class CayuTransportFake:
            def submit_task(self, payload):
                return {"runtime_execution_id": "cayu-task-1", "status": "completed"}

            def inspect_task(self, runtime_execution_id):
                return {"id": runtime_execution_id, "status": "needs_attention"}

        adapter = CayuRuntimeAdapter(CayuTransportFake())
        submission = adapter.submit(self.request())
        self.assertEqual(submission.runtime_execution_id, "cayu-task-1")
        self.assertEqual(submission.status, "SUCCEEDED")
        self.assertEqual(adapter.inspect("cayu-task-1")["scc_status"], "UNKNOWN")

    def test_cayu_adapter_fails_closed_without_transport(self):
        adapter = CayuRuntimeAdapter()
        with self.assertRaises(RuntimeUnavailableError):
            adapter.inspect("execution-1")


if __name__ == "__main__":
    unittest.main()
