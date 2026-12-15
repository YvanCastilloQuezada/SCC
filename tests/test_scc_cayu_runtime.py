from __future__ import annotations

import json
import unittest
from urllib.error import URLError
from unittest.mock import patch

from scc_core.models import OperationRequest
from scc_core.runtime import CayuHTTPTransport, CayuRuntimeAdapter
from scc_core.store import SQLiteStore


class FakeResponse:
    def __init__(self, payload):
        self.payload = json.dumps(payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, limit=-1):
        return self.payload[:limit]


class CayuHTTPTransportTests(unittest.TestCase):
    def setUp(self):
        self.transport = CayuHTTPTransport(
            base_url="http://127.0.0.1:8000",
            bearer_token="test-token-not-real",
            task_type="scc.execute",
        )
        payload = {"objective": "test execution"}
        self.request = OperationRequest(
            operation_id="op-stable-001",
            idempotency_key="key-001",
            project_id="project-001",
            task_id="task-001",
            actor_id="principal-001",
            action="code.change",
            payload=payload,
            payload_digest=SQLiteStore.digest_payload({
                "project_id": "project-001",
                "task_id": "task-001",
                "actor_id": "principal-001",
                "action": "code.change",
                "payload": payload,
            }),
            created_at="",
        )

    def test_declared_task_submission_and_status_mapping(self):
        calls = []

        def fake_urlopen(request, timeout):
            calls.append(request)
            if request.get_method() == "GET" and request.full_url.endswith("/task-types"):
                return FakeResponse({"task_types": [{"name": "scc.execute"}]})
            if request.get_method() == "POST" and request.full_url.endswith("/tasks"):
                body = json.loads(request.data)
                self.assertEqual(body["operation_id"], "op-stable-001")
                self.assertEqual(body["type"], "scc.execute")
                return FakeResponse({"task_id": "cayu-task-001"})
            if request.get_method() == "GET" and request.full_url.endswith("/tasks/cayu-task-001"):
                return FakeResponse({"id": "cayu-task-001", "status": "pending"})
            raise AssertionError(f"Unexpected request: {request.get_method()} {request.full_url}")

        adapter = CayuRuntimeAdapter(self.transport)
        with patch("scc_core.runtime.urlopen", side_effect=fake_urlopen):
            result = adapter.submit(self.request)

        self.assertEqual(result.runtime_name, "cayu")
        self.assertEqual(result.runtime_execution_id, "cayu-task-001")
        self.assertEqual(result.status, "QUEUED")
        self.assertEqual(len(calls), 3)

    def test_basic_auth_header_matches_cayu_basic_auth_server(self):
        transport = CayuHTTPTransport(
            base_url="http://127.0.0.1:8000",
            basic_username="scc-service",
            basic_password="test-password",
            task_type="scc.execute",
        )
        captured = []

        def fake_urlopen(request, timeout):
            captured.append(request)
            return FakeResponse({"task_types": []})

        with patch("scc_core.runtime.urlopen", side_effect=fake_urlopen):
            transport._request("GET", "/task-types")

        self.assertEqual(captured[0].get_header("Authorization"), "Basic c2NjLXNlcnZpY2U6dGVzdC1wYXNzd29yZA==")

    def test_auth_modes_must_be_exclusive(self):
        with self.assertRaises(Exception):
            CayuHTTPTransport(
                base_url="http://127.0.0.1:8000",
                bearer_token="token",
                basic_username="user",
                basic_password="password",
                task_type="scc.execute",
            )

    def test_lost_http_ack_can_repeat_same_cayu_operation_receipt(self):
        calls = []
        post_attempts = 0

        def fake_urlopen(request, timeout):
            nonlocal post_attempts
            calls.append(request)
            if request.get_method() == "GET" and request.full_url.endswith("/task-types"):
                return FakeResponse({"task_types": [{"name": "scc.execute"}]})
            if request.get_method() == "POST" and request.full_url.endswith("/tasks"):
                post_attempts += 1
                if post_attempts == 1:
                    raise URLError("simulated response loss")
                return FakeResponse({"task_id": "cayu-task-stable"})
            if request.get_method() == "GET" and request.full_url.endswith("/tasks/cayu-task-stable"):
                return FakeResponse({"id": "cayu-task-stable", "status": "pending"})
            raise AssertionError(f"Unexpected request: {request.get_method()} {request.full_url}")

        adapter = CayuRuntimeAdapter(self.transport)
        with patch("scc_core.runtime.urlopen", side_effect=fake_urlopen):
            with self.assertRaises(Exception):
                adapter.submit(self.request)
            recovered = adapter.submit(self.request)

        posts = [
            json.loads(call.data)
            for call in calls
            if call.get_method() == "POST"
        ]
        self.assertEqual(len(posts), 2)
        self.assertEqual(posts[0], posts[1])
        self.assertEqual(recovered.runtime_execution_id, "cayu-task-stable")
        self.assertEqual(recovered.status, "QUEUED")


if __name__ == "__main__":
    unittest.main()
