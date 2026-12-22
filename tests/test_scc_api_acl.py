from __future__ import annotations

import io
import json
import tempfile
import unittest
from pathlib import Path

from scc_core.api import create_app
from scc_core.copilot import CopilotResponse
from scc_core.copilot_memory import CopilotMemoryStore, SCCCopilotSessionService
from scc_core.identity import AuthenticatedPrincipal
from scc_core.project_access import ProjectAccessStore
from scc_core.project_director import ProjectDirectorStore
from scc_core.service import SCCService
from scc_core.store import SQLiteStore


class NoopRuntime:
    def submit(self, request):
        from scc_core.runtime import RuntimeSubmission
        return RuntimeSubmission("test", "exec-1", "QUEUED")

    def inspect(self, execution_id):
        return {"status": "queued"}


class AllowAuthorizer:
    def authorize(self, **_kwargs):
        return True


def trusted_resolver(environ):
    principal_id = environ.get("test.principal_id")
    if not principal_id:
        return None
    return AuthenticatedPrincipal(
        principal_id,
        frozenset({
            "copilot:use", "execution:dispatch", "execution:prepare",
            "execution:read", "execution:approve", "project:create",
            "project:edit", "project:admin",
        }),
        "test-issuer",
    )


class SCCProjectACLAPITests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.database = Path(self.temp.name) / "scc.sqlite3"
        self.store = SQLiteStore(self.database)
        self.service = SCCService(self.store, NoopRuntime(), AllowAuthorizer())
        self.access = ProjectAccessStore(self.database)
        self.director = ProjectDirectorStore(self.database)
        self.app = create_app(
            self.service, "test-token", principal_resolver=trusted_resolver
        )

    def tearDown(self):
        self.temp.cleanup()

    def request(self, method, path, body=None, *, principal=None, query=""):
        raw = b"" if body is None else json.dumps(body).encode("utf-8")
        environ = {
            "REQUEST_METHOD": method,
            "PATH_INFO": path,
            "QUERY_STRING": query,
            "CONTENT_LENGTH": str(len(raw)),
            "wsgi.input": io.BytesIO(raw),
            "HTTP_AUTHORIZATION": "Bearer test-token",
        }
        if principal:
            environ["test.principal_id"] = principal
        captured = {}

        def start_response(status, _headers):
            captured["status"] = status

        payload = b"".join(self.app(environ, start_response))
        return captured["status"], json.loads(payload)

    def project(self, owner="owner"):
        project = self.store.create_project("Private")
        self.access.grant_access(
            project_id=project.project_id,
            principal_id=owner,
            role="OWNER",
            granted_by=owner,
        )
        return {"project_id": project.project_id, "name": project.name}

    def test_trusted_project_create_bootstraps_owner_atomically(self):
        status, project = self.request(
            "POST", "/v1/projects", {"name": "Bootstrapped"},
            principal="creator",
        )
        self.assertEqual(status, "201 Created")
        self.assertTrue(self.access.has_access(
            project_id=project["project_id"], principal_id="creator",
            minimum_role="OWNER",
        ))
        self.assertEqual(
            self.access.list_accessible_project_ids(principal_id="creator"),
            [project["project_id"]],
        )

    def test_project_session_requires_acl_and_rechecks_each_turn(self):
        project = self.project()
        denied, _ = self.request(
            "POST", "/v1/copilot/sessions",
            {"title": "No access", "project_id": project["project_id"]},
            principal="outsider",
        )
        self.assertEqual(denied, "403 Forbidden")

        self.access.grant_access(
            project_id=project["project_id"],
            principal_id="member",
            role="VIEWER",
            granted_by="owner",
        )

        class FakeCopilot:
            def respond(self, message, *, history=(), project_id=None):
                return CopilotResponse("ok", (), 1)

        sessions = SCCCopilotSessionService(
            copilot=FakeCopilot(),
            memory=CopilotMemoryStore(self.database),
        )
        self.app = create_app(
            self.service, "test-token", copilot_sessions=sessions,
            principal_resolver=trusted_resolver,
        )
        created, session = self.request(
            "POST", "/v1/copilot/sessions",
            {"title": "Member session", "project_id": project["project_id"]},
            principal="member",
        )
        self.assertEqual(created, "201 Created")

        self.access.revoke_access(
            project_id=project["project_id"],
            principal_id="member",
            revoked_by="owner",
        )
        denied_turn, _ = self.request(
            "POST", f"/v1/copilot/sessions/{session['session_id']}/turn",
            {"message": "continue"}, principal="member",
        )
        self.assertEqual(denied_turn, "403 Forbidden")

    def test_objective_read_requires_project_membership(self):
        project = self.project()
        objective = self.director.create_objective(project["project_id"], "Goal")
        allowed, goals = self.request(
            "GET", "/v1/objectives", principal="owner",
            query="project_id=" + project["project_id"],
        )
        self.assertEqual(allowed, "200 OK")
        self.assertEqual(goals[0]["objective_id"], objective.objective_id)

        denied, _ = self.request(
            "GET", "/v1/objectives", principal="outsider",
            query="project_id=" + project["project_id"],
        )
        self.assertEqual(denied, "403 Forbidden")

    def test_plan_details_require_project_membership(self):
        from scc_core.planning import PlannedTask
        project = self.project()
        objective = self.director.create_objective(project["project_id"], "Goal")
        task = self.store.create_task(project["project_id"], "Task")
        plan = self.director.create_plan_revision(
            objective.objective_id, [PlannedTask(task.task_id)]
        )
        allowed, _ = self.request(
            "GET", f"/v1/plan-revisions/{plan.plan_id}", principal="owner"
        )
        denied, _ = self.request(
            "GET", f"/v1/plan-revisions/{plan.plan_id}", principal="outsider"
        )
        self.assertEqual(allowed, "200 OK")
        self.assertEqual(denied, "403 Forbidden")

    def test_snapshot_routes_enforce_project_role_and_explicit_permissions(self):
        project = self.project(owner="owner")
        denied_viewer, _ = self.request(
            "POST", "/v1/operations/snapshots",
            {"project_id": project["project_id"]}, principal="viewer",
        )
        self.assertEqual(denied_viewer, "403 Forbidden")

        self.access.grant_access(
            project_id=project["project_id"], principal_id="viewer",
            role="VIEWER", granted_by="owner",
        )
        denied_viewer, _ = self.request(
            "POST", "/v1/operations/snapshots",
            {"project_id": project["project_id"]}, principal="viewer",
        )
        self.assertEqual(denied_viewer, "403 Forbidden")

        # An OWNER passes project ACL, then receives schema validation because
        # the test intentionally omits the preparation contract.
        invalid, body = self.request(
            "POST", "/v1/operations/snapshots",
            {"project_id": project["project_id"]}, principal="owner",
        )
        self.assertEqual(invalid, "400 Bad Request")
        self.assertIn("Missing required fields", body["error"])

        # The snapshot read endpoint requires an explicit project scope and
        # never falls back to an unscoped listing.
        denied_read, _ = self.request(
            "GET", "/v1/operations/snapshots/pcs-does-not-exist",
            principal="outsider", query="project_id=" + project["project_id"],
        )
        self.assertEqual(denied_read, "403 Forbidden")

    def test_snapshot_routes_require_capability_permissions(self):
        project = self.project(owner="owner")
        self.app = create_app(
            self.service, "test-token",
            principal_resolver=lambda _environ: AuthenticatedPrincipal(
                "owner", frozenset({"execution:read"}), "test-issuer"
            ),
        )
        denied, body = self.request(
            "POST", "/v1/operations/snapshots",
            {"project_id": project["project_id"]}, principal="owner",
        )
        self.assertEqual(denied, "403 Forbidden")
        self.assertEqual(body["error"], "forbidden")

    def test_unscoped_project_collections_are_denied(self):
        for path in ("/v1/projects", "/v1/tasks", "/v1/operations", "/v1/objectives"):
            status, _ = self.request("GET", path, principal="owner")
            self.assertEqual(status, "403 Forbidden")


if __name__ == "__main__":
    unittest.main()
