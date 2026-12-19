from __future__ import annotations

import io
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from scc_core.api import create_app
from scc_core.cayu_integration import build_cayu_scc_integration
from scc_core.governed_dispatch import DispatchPolicyDecision, GovernedDispatchCoordinator
from scc_core.identity import AuthenticatedPrincipal
from scc_core.models import OperationStatus
from scc_core.planning import PlannedTask
from scc_core.project_director import ProjectDirectorStore
from scc_core.runtime import RuntimeSubmission
from scc_core.service import SCCService
from scc_core.store import SQLiteStore


class AllowPolicy:
    def evaluate(self, **kwargs):
        return DispatchPolicyDecision(
            decision="ALLOW",
            policy_version="api-test-policy-v1",
            limits={},
            expires_at=(datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat(),
        )


class Runtime:
    runtime_name = "test-runtime"

    def __init__(self):
        self.calls = 0

    def submit(self, request):
        self.calls += 1
        return RuntimeSubmission("test-runtime", "remote-task-1", "QUEUED")

    def inspect(self, runtime_execution_id):
        return {"id": runtime_execution_id, "status": "pending"}


def invoke_wsgi(app, path, body, *, token="scc-api-token"):
    raw = json.dumps(body).encode()
    environ = {
        "REQUEST_METHOD": "POST",
        "PATH_INFO": path,
        "QUERY_STRING": "",
        "CONTENT_LENGTH": str(len(raw)),
        "wsgi.input": io.BytesIO(raw),
        "HTTP_AUTHORIZATION": f"Bearer {token}",
    }
    captured = {}
    def start_response(status, headers):
        captured["status"] = status
        captured["headers"] = headers
    result = b"".join(app(environ, start_response))
    return captured["status"], json.loads(result.decode())


class SCCCayuServiceWiringTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.database = Path(self.temp.name) / "scc.sqlite3"
        self.store = SQLiteStore(self.database)
        self.project = self.store.create_project("API dispatch project")
        self.task = self.store.create_task(self.project.project_id, "Governed task")
        director = ProjectDirectorStore(self.database)
        objective = director.create_objective(self.project.project_id, "Execute safely")
        draft = director.create_plan_revision(
            objective.objective_id, [PlannedTask(self.task.task_id)]
        )
        self.plan = director.publish_plan_revision(draft.plan_id)
        self.runtime = Runtime()
        self.coordinator = GovernedDispatchCoordinator(
            store=self.store,
            runtime=self.runtime,
            policy=AllowPolicy(),
            execution_enabled=True,
        )
        self.service = SCCService(
            self.store, self.runtime, governed_dispatch=self.coordinator
        )
        self.body = {
            "project_id": self.project.project_id,
            "plan_id": self.plan.plan_id,
            "task_id": self.task.task_id,
            "action": "code.change",
            "payload": {"objective": "execute"},
            "idempotency_key": "api-dispatch-001",
        }

    def tearDown(self):
        self.temp.cleanup()

    def test_api_dispatch_requires_trusted_principal_resolver(self):
        app = create_app(self.service, "scc-api-token")
        status, body = invoke_wsgi(app, "/v1/operations/dispatch", self.body)
        self.assertEqual(status, "403 Forbidden")
        self.assertEqual(body["error"], "forbidden")
        self.assertEqual(self.runtime.calls, 0)

    def test_api_dispatch_uses_trusted_principal_and_governed_coordinator(self):
        principal = AuthenticatedPrincipal(
            principal_id="verified-user-42",
            permissions=frozenset({"execution:dispatch"}),
            issuer="test-issuer",
        )
        app = create_app(
            self.service,
            "scc-api-token",
            principal_resolver=lambda environ: principal,
        )
        status, body = invoke_wsgi(app, "/v1/operations/dispatch", self.body)
        self.assertEqual(status, "202 Accepted")
        self.assertEqual(body["actor_id"], "verified-user-42")
        self.assertEqual(body["status"], OperationStatus.QUEUED.value)
        self.assertEqual(body["runtime_execution_id"], "remote-task-1")
        self.assertEqual(self.runtime.calls, 1)

    def test_cayu_factory_builds_disabled_runtime_without_network_or_worker(self):
        integration = build_cayu_scc_integration(
            self.store,
            base_url="http://127.0.0.1:8000",
            bearer_token="test-token-not-real",
            task_type="scc.execute",
        )
        self.assertEqual(integration.runtime.runtime_name, "cayu")
        self.assertFalse(integration.dispatch.execution_enabled)

    def test_legacy_service_path_cannot_dispatch_without_governed_coordinator(self):
        legacy_service = SCCService(self.store, self.runtime)
        with self.assertRaisesRegex(Exception, "governed dispatch is not configured"):
            legacy_service.dispatch(
                project_id=self.project.project_id,
                plan_id=self.plan.plan_id,
                task_id=self.task.task_id,
                principal_id="verified-user-42",
                action="code.change",
                payload={},
                idempotency_key="legacy-bypass",
            )
        self.assertEqual(self.runtime.calls, 0)


if __name__ == "__main__":
    unittest.main()
