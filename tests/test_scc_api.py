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
from scc_core.errors import ValidationError
from scc_core.service import SCCService
from scc_core.execution_governance import ExecutionGovernanceStore, opportunity_request_digest
from scc_core.motor_registry import MotorRegistry
from scc_core.budget_ledger import BudgetLedger
from scc_core.store import SQLiteStore
from scc_core.project_memory_candidates import ProjectMemoryCandidateStore
from scc_core.project_memory_contradiction_staging import ProjectMemoryContradictionStager
from scc_core.project_memory_ingestion import ProjectMemoryIngestionService
from scc_core.project_memory_sources import ProjectMemorySourceStore
from scc_core.project_memory_contradiction_review import ProjectMemoryContradictionReviewQueue
from scc_core.project_memory import ProjectMemoryStore


class DenyAuthorizer:
    def authorize(self, **_kwargs):
        return False


class AllowAuthorizer:
    def authorize(self, **_kwargs):
        return True


class NoopRuntime:
    runtime_name = "noop"

    def submit(self, request):
        from scc_core.runtime import RuntimeSubmission
        return RuntimeSubmission("noop", "exec-1", "QUEUED")

    def inspect(self, execution_id):
        return {"runtime_execution_id": execution_id, "status": "pending"}


def trusted_test_resolver(environ):
    """Test double for upstream middleware after successful verification."""
    principal_id = environ.get("scc.authenticated_principal")
    if not isinstance(principal_id, str) or not principal_id.strip():
        return None
    return AuthenticatedPrincipal(
        principal_id, frozenset({"copilot:use"}), "test-issuer"
    )


class SCCAPITests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        store = SQLiteStore(Path(self.temp.name) / "scc.sqlite3")
        self.service = SCCService(store, NoopRuntime(), AllowAuthorizer())
        self.app = create_app(self.service, "unit-test-token")

    def tearDown(self):
        self.temp.cleanup()

    def request(self, method="GET", path="/health", body=None, token="unit-test-token", query="", principal=None):
        raw = b"" if body is None else json.dumps(body).encode("utf-8")
        environ = {
            "REQUEST_METHOD": method,
            "PATH_INFO": path,
            "QUERY_STRING": query,
            "CONTENT_LENGTH": str(len(raw)),
            "wsgi.input": io.BytesIO(raw),
            "HTTP_AUTHORIZATION": f"Bearer {token}" if token else "",
            "scc.authenticated_principal": principal,
        }
        captured = {}

        def start_response(status, headers):
            captured["status"] = status
            captured["headers"] = dict(headers)

        response = b"".join(self.app(environ, start_response))
        return captured, json.loads(response)


    def test_federated_peer_api_requires_admin_and_binds_verified_credential(self):
        from scc_core.identity import AuthenticatedPrincipal

        project = self.service.create_project("Federated API project")
        current = {
            "principal": AuthenticatedPrincipal(
                "scc-admin", frozenset({"federation:admin"}), "scc-local"
            )
        }
        self.app = create_app(
            self.service, "unit-test-token",
            principal_resolver=lambda _env: current["principal"],
        )
        registration = {
            "issuer": "https://partner.example/issuer",
            "subject": "agent:planner",
            "endpoint": "https://partner.example/scc",
            "credential_key_id": "partner-kid",
            "credential_fingerprint": "a" * 64,
            "project_ids": [project.project_id],
            "capabilities": ["project:read"],
        }
        result, peer = self.request("POST", "/v1/federated-peers", registration)
        self.assertEqual(result["status"], "201 Created")
        self.assertTrue(peer["created"])

        current["principal"] = AuthenticatedPrincipal(
            "agent:planner", frozenset({"federation:access"}),
            "https://partner.example/issuer", None,
            "partner-kid", "a" * 64,
        )
        result, allowed = self.request(
            "GET", "/v1/federation/authorize",
            query=f"project_id={project.project_id}&capability=project%3Aread",
        )
        self.assertEqual(result["status"], "200 OK")
        self.assertTrue(allowed["authorized"])

        result, denied = self.request(
            "GET", "/v1/federation/authorize",
            query=f"project_id={project.project_id}&capability=project%3Aadmin",
        )
        self.assertEqual(result["status"], "409 Conflict")
        self.assertNotIn("authorized", denied)

        current["principal"] = AuthenticatedPrincipal(
            "untrusted", frozenset({"federation:access"}), "https://partner.example/issuer",
            None, "partner-kid", "b" * 64,
        )
        result, denied = self.request(
            "GET", "/v1/federation/authorize",
            query=f"project_id={project.project_id}&capability=project%3Aread",
        )
        self.assertEqual(result["status"], "404 Not Found")

    def test_federated_peer_registration_rejects_non_admin(self):
        from scc_core.identity import AuthenticatedPrincipal

        self.app = create_app(
            self.service, "unit-test-token",
            principal_resolver=lambda _env: AuthenticatedPrincipal(
                "worker", frozenset({"execution:worker"}), "test-issuer"
            ),
        )
        result, body = self.request("POST", "/v1/federated-peers", {})
        self.assertEqual(result["status"], "403 Forbidden")
        self.assertEqual(body["error"], "forbidden")

    def test_budget_attribution_api_requires_explicit_read_permission(self):
        from scc_core.identity import AuthenticatedPrincipal

        current = {
            "principal": AuthenticatedPrincipal(
                "worker", frozenset({"execution:worker"}), "test-issuer"
            )
        }
        self.app = create_app(
            self.service, "unit-test-token",
            principal_resolver=lambda _env: current["principal"],
        )
        denied, body = self.request("GET", "/v1/budget/attribution")
        self.assertEqual(denied["status"], "403 Forbidden")
        self.assertEqual(body["error"], "forbidden")

        current["principal"] = AuthenticatedPrincipal(
            "auditor", frozenset({"execution:budget:read"}), "test-issuer"
        )
        allowed, report = self.request("GET", "/v1/budget/attribution")
        self.assertEqual(allowed["status"], "200 OK")
        self.assertEqual(report["groups"], [])
        self.assertEqual(
            report["provider_model_attribution"],
            "unavailable_without_verified_provider_receipt",
        )

    def test_authentication_required(self):
        result, body = self.request(token="")
        self.assertEqual(result["status"], "401 Unauthorized")
        self.assertEqual(body["error"], "unauthorized")

    def test_health_and_project_creation(self):
        result, body = self.request()
        self.assertEqual(result["status"], "200 OK")
        self.assertEqual(body["service"], "scc")

        result, project = self.request(
            "POST", "/v1/projects", {"name": "API project"}
        )
        self.assertEqual(result["status"], "201 Created")
        self.assertEqual(project["name"], "API project")

    def test_dispatch_requires_trusted_principal_and_ignores_body_actor(self):
        _, project = self.request("POST", "/v1/projects", {"name": "API project"})
        _, task = self.request("POST", "/v1/tasks", {
            "project_id": project["project_id"],
            "title": "Run test suite",
        })

        result, body = self.request("POST", "/v1/operations/dispatch", {
            "project_id": project["project_id"],
            "task_id": task["task_id"],
            "actor_id": "untrusted-body-value",
            "action": "run_tests",
            "payload": {"command": "pytest"},
            "idempotency_key": "api-op-001",
        })

        self.assertEqual(result["status"], "403 Forbidden")
        self.assertEqual(body["error"], "forbidden")

    def test_general_dispatch_requires_verified_motor_binding(self):
        previous = self.app
        self.app = create_app(
            self.service,
            "unit-test-token",
            principal_resolver=lambda _env: AuthenticatedPrincipal(
                "trusted-owner-without-motor",
                frozenset({"execution:dispatch"}),
                "test-issuer",
            ),
        )
        try:
            result, body = self.request(
                "POST", "/v1/operations/dispatch",
                {
                    "project_id": "project-1",
                    "plan_id": "plan-1",
                    "task_id": "task-1",
                    "action": "run_tests",
                    "payload": {},
                    "idempotency_key": "missing-motor-1",
                    "target_motor_id": "unregistered-client-choice",
                },
            )
            self.assertEqual(result["status"], "403 Forbidden")
            self.assertEqual(body["error"], "forbidden")
        finally:
            self.app = previous

    def test_dispatcher_selects_only_registered_active_target_without_worker_binding(self):
        from unittest.mock import patch

        registry = MotorRegistry(self.service.store.database)
        registry.register_motor(
            "motor-cayu-1", "cayu-opencode-ecc", created_by="test-bootstrap"
        )
        self.app = create_app(
            self.service,
            "unit-test-token",
            principal_resolver=lambda _env: AuthenticatedPrincipal(
                "human-dispatcher-1", frozenset({"execution:dispatch"}), "test-dispatch-issuer"
            ),
        )
        payload = {
            "project_id": "project-1",
            "plan_id": "plan-1",
            "task_id": "task-1",
            "action": "evaluate",
            "payload": {"scope": "test"},
            "idempotency_key": "dispatch-target-1",
            "target_motor_id": "motor-cayu-1",
        }
        with patch.object(self.service, "dispatch", return_value={"accepted": True}) as dispatch:
            result, body = self.request(
                "POST", "/v1/operations/dispatch", payload,
                principal="human-dispatcher-1",
            )
        self.assertEqual(result["status"], "202 Accepted")
        self.assertTrue(body["accepted"])
        self.assertEqual(dispatch.call_args.kwargs["motor_id"], "motor-cayu-1")
        self.assertEqual(
            dispatch.call_args.kwargs["principal_id"], "human-dispatcher-1"
        )

        payload["target_motor_id"] = "unregistered-motor"
        with patch.object(self.service, "dispatch") as dispatch:
            denied, response = self.request(
                "POST", "/v1/operations/dispatch", payload,
                principal="human-dispatcher-1",
            )
        self.assertEqual(denied["status"], "403 Forbidden")
        self.assertEqual(response["error"], "forbidden")
        dispatch.assert_not_called()

    def test_dispatch_denied_when_authorizer_denies(self):
        self.service.authorizer = DenyAuthorizer()
        _, project = self.request("POST", "/v1/projects", {"name": "Denied"})
        _, task = self.request("POST", "/v1/tasks", {
            "project_id": project["project_id"], "title": "Must not run"
        })
        result, body = self.request("POST", "/v1/operations/dispatch", {
            "project_id": project["project_id"], "task_id": task["task_id"],
            "actor_id": "untrusted-body-value", "action": "execute",
            "payload": {}, "idempotency_key": "denied-1",
        })
        self.assertEqual(result["status"], "403 Forbidden")
        self.assertEqual(body["error"], "forbidden")


    def test_project_director_objective_and_plan_api_lifecycle(self):
        _, project = self.request("POST", "/v1/projects", {"name": "Director API"})
        result, objective = self.request("POST", "/v1/objectives", {
            "project_id": project["project_id"], "title": "Deliver milestone",
            "description": "API lifecycle test",
        })
        self.assertEqual(result["status"], "201 Created")
        _, task_a = self.request("POST", "/v1/tasks", {
            "project_id": project["project_id"], "title": "Foundation"
        })
        _, task_b = self.request("POST", "/v1/tasks", {
            "project_id": project["project_id"], "title": "Integration"
        })
        result, revision = self.request(
            "POST", f"/v1/objectives/{objective['objective_id']}/plans",
            {"tasks": [
                {"task_id": task_a["task_id"], "priority": 80},
                {"task_id": task_b["task_id"], "depends_on": [task_a["task_id"]]},
            ]},
        )
        self.assertEqual(result["status"], "201 Created")
        self.assertEqual(revision["status"], "DRAFT")
        self.assertEqual(revision["waves"], [[task_a["task_id"]], [task_b["task_id"]]])
        result, listed = self.request("GET", f"/v1/objectives/{objective['objective_id']}/plans")
        self.assertEqual(result["status"], "200 OK")
        self.assertEqual(len(listed), 1)
        result, plan_tasks = self.request(
            "GET", f"/v1/plan-revisions/{revision['plan_id']}/tasks"
        )
        self.assertEqual(result["status"], "200 OK")
        self.assertEqual(len(plan_tasks), 2)
        result, published = self.request(
            "POST", f"/v1/plan-revisions/{revision['plan_id']}/publish", {}
        )
        self.assertEqual(result["status"], "200 OK")
        self.assertEqual(published["status"], "PUBLISHED")

    def test_project_director_requires_project_id_and_valid_task_array(self):
        result, body = self.request("GET", "/v1/objectives")
        self.assertEqual(result["status"], "400 Bad Request")
        self.assertIn("project_id", body["error"])
        _, project = self.request("POST", "/v1/projects", {"name": "Bad plan"})
        _, objective = self.request("POST", "/v1/objectives", {
            "project_id": project["project_id"], "title": "Objective"
        })
        result, body = self.request(
            "POST", f"/v1/objectives/{objective['objective_id']}/plans",
            {"tasks": "invalid"},
        )
        self.assertEqual(result["status"], "400 Bad Request")
        self.assertIn("tasks", body["error"])

    def test_copilot_http_requires_trusted_principal_and_persists_session_turn(self):
        class FakeCopilot:
            def respond(self, message, *, history=()):
                return CopilotResponse(f"Respuesta: {message}", (), 1)

        memory = CopilotMemoryStore(self.service.store.database)
        sessions = SCCCopilotSessionService(copilot=FakeCopilot(), memory=memory)
        self.app = create_app(
            self.service, "unit-test-token", copilot_sessions=sessions,
            principal_resolver=trusted_test_resolver,
        )
        denied, _ = self.request("POST", "/v1/copilot/sessions", {"title": "Sin identidad"})
        self.assertEqual(denied["status"], "403 Forbidden")

        created, session = self.request(
            "POST", "/v1/copilot/sessions", {"title": "SCC session"}, principal="user-a"
        )
        self.assertEqual(created["status"], "201 Created")
        self.assertEqual(session["principal_id"], "user-a")

        turn, response = self.request(
            "POST", "/v1/copilot/sessions/" + session["session_id"] + "/turn",
            {"message": "Resume el proyecto"}, principal="user-a"
        )
        self.assertEqual(turn["status"], "200 OK")
        self.assertEqual(response["content"], "Respuesta: Resume el proyecto")
        history = memory.get_history(session_id=session["session_id"], principal_id="user-a")
        self.assertEqual([item.role for item in history], ["user", "assistant"])

        foreign, body = self.request(
            "POST", "/v1/copilot/sessions/" + session["session_id"] + "/turn",
            {"message": "No autorizado"}, principal="user-b"
        )
        self.assertEqual(foreign["status"], "404 Not Found")
        self.assertEqual(body["error"], "Copilot session not found")

    def test_copilot_http_rejects_untyped_or_unprivileged_principals(self):
        class FakeCopilot:
            def respond(self, message, *, history=()):
                return CopilotResponse("must not run", (), 1)

        sessions = SCCCopilotSessionService(
            copilot=FakeCopilot(), memory=CopilotMemoryStore(self.service.store.database)
        )

        self.app = create_app(
            self.service, "unit-test-token", copilot_sessions=sessions,
            principal_resolver=lambda environ: environ.get("scc.authenticated_principal"),
        )
        untyped, _ = self.request(
            "POST", "/v1/copilot/sessions", {"title": "Unverified"},
            principal="user-a",
        )
        self.assertEqual(untyped["status"], "403 Forbidden")

        self.app = create_app(
            self.service, "unit-test-token", copilot_sessions=sessions,
            principal_resolver=lambda _environ: AuthenticatedPrincipal(
                "user-a", frozenset(), "test-issuer"
            ),
        )
        unprivileged, body = self.request(
            "POST", "/v1/copilot/sessions", {"title": "No permission"},
            principal="user-a",
        )
        self.assertEqual(unprivileged["status"], "403 Forbidden")
        self.assertEqual(body["error"], "forbidden")

    def test_authenticated_principal_rejects_invalid_claims(self):
        with self.assertRaises(ValidationError):
            AuthenticatedPrincipal("user-a", {"copilot:use"}, "test-issuer")
        with self.assertRaises(ValidationError):
            AuthenticatedPrincipal("user-a", frozenset({"bad\npermission"}), "test-issuer")
        with self.assertRaises(ValidationError):
            AuthenticatedPrincipal(" " * 2, frozenset(), "test-issuer")

    def test_copilot_http_rejects_client_supplied_identity_fields(self):
        class FakeCopilot:
            def respond(self, message, *, history=()):
                return CopilotResponse("ok", (), 1)

        sessions = SCCCopilotSessionService(
            copilot=FakeCopilot(), memory=CopilotMemoryStore(self.service.store.database)
        )
        self.app = create_app(
            self.service, "unit-test-token", copilot_sessions=sessions,
            principal_resolver=trusted_test_resolver,
        )
        result, body = self.request(
            "POST", "/v1/copilot/sessions",
            {"title": "Spoof", "principal_id": "admin"}, principal="user-a"
        )
        self.assertEqual(result["status"], "400 Bad Request")
        self.assertIn("unsupported", body["error"])

    def test_contradiction_dossier_http_endpoint_is_read_only_and_project_scoped(self):
        _, project = self.request(
            "POST", "/v1/projects", {"name": "Dossier API project"}
        )
        # Initialize the memory schema before stores that depend on it.
        ProjectMemoryStore(self.service.store.database)
        sources = ProjectMemorySourceStore(self.service.store.database)
        candidates = ProjectMemoryCandidateStore(self.service.store.database)
        ingestion = ProjectMemoryIngestionService(sources, candidates)
        ingestion.ingest_text_document(
            project_id=project["project_id"], source_ref="api-left.md",
            title="API left", content="Dato: El sistema usa SQLite.",
            media_type="text/markdown",
        )
        ingestion.ingest_text_document(
            project_id=project["project_id"], source_ref="api-right.md",
            title="API right", content="Dato: El sistema no usa SQLite.",
            media_type="text/markdown",
        )
        staged = ProjectMemoryContradictionStager(
            str(self.service.store.database)
        ).stage_project(project_id=project["project_id"])
        self.assertEqual(staged.findings_count, 1)
        case_id = staged.case_ids[0]

        result, dossier = self.request(
            "GET",
            f"/v1/projects/{project['project_id']}/contradictions/{case_id}/dossier",
        )
        self.assertEqual(result["status"], "200 OK")
        self.assertEqual(dossier["project_id"], project["project_id"])
        self.assertEqual(dossier["case_id"], case_id)
        self.assertEqual(dossier["review_status"], "PENDING_REVIEW")
        self.assertEqual(len(dossier["sides"]), 2)
        self.assertEqual(dossier["completeness"], "RESOLVED")
        self.assertIn("timeline", dossier)
        self.assertIn("INGESTION_COMPLETED", [item["event_type"] for item in dossier["timeline"]])
        self.assertEqual(dossier["timeline"][-1]["event_type"], "PENDING_REVIEW")

        foreign, body = self.request(
            "GET",
            f"/v1/projects/other-project/contradictions/{case_id}/dossier",
        )
        self.assertEqual(foreign["status"], "404 Not Found")
        self.assertIn("not found", body["error"].lower())

    def test_project_contradiction_list_is_paginated_filtered_and_scoped(self):
        _, project_a = self.request("POST", "/v1/projects", {"name": "Contradictions A"})
        _, project_b = self.request("POST", "/v1/projects", {"name": "Contradictions B"})
        queue = ProjectMemoryContradictionReviewQueue(self.service.store.database)

        created = []
        for index in range(3):
            created.append(queue.create_case(
                project_id=project_a["project_id"],
                left_content=f"A left statement {index}",
                right_content=f"A right statement {index}",
                left_category="FACT", right_category="FACT",
                left_source_ref=f"a-left-{index}.md",
                right_source_ref=f"a-right-{index}.md",
            ))
        queue.create_case(
            project_id=project_b["project_id"],
            left_content="B left", right_content="B right",
            left_category="FACT", right_category="FACT",
            left_source_ref="b-left.md", right_source_ref="b-right.md",
        )
        queue.review_case(
            project_id=project_a["project_id"], case_id=created[0].case_id,
            expected="CONFLICT", reviewer="reviewer-test",
            annotation_rationale="Explicit opposite assertions.",
        )

        first, page_one = self.request(
            "GET", f"/v1/projects/{project_a['project_id']}/contradictions",
            query="limit=2&offset=0",
        )
        self.assertEqual(first["status"], "200 OK")
        self.assertEqual(len(page_one["items"]), 2)
        self.assertEqual(page_one["pagination"], {
            "limit": 2, "offset": 0, "total": 3, "has_more": True,
        })
        self.assertTrue(all(item["project_id"] == project_a["project_id"]
                            for item in page_one["items"]))

        second, page_two = self.request(
            "GET", f"/v1/projects/{project_a['project_id']}/contradictions",
            query="limit=2&offset=2",
        )
        self.assertEqual(second["status"], "200 OK")
        self.assertEqual(len(page_two["items"]), 1)
        self.assertFalse(page_two["pagination"]["has_more"])

        reviewed, reviewed_page = self.request(
            "GET", f"/v1/projects/{project_a['project_id']}/contradictions",
            query="status=REVIEWED&limit=10&offset=0",
        )
        self.assertEqual(reviewed["status"], "200 OK")
        self.assertEqual(reviewed_page["pagination"]["total"], 1)
        self.assertEqual(reviewed_page["items"][0]["status"], "REVIEWED")

        isolated, project_b_page = self.request(
            "GET", f"/v1/projects/{project_b['project_id']}/contradictions",
        )
        self.assertEqual(isolated["status"], "200 OK")
        self.assertEqual(project_b_page["pagination"]["total"], 1)
        self.assertEqual(project_b_page["items"][0]["project_id"], project_b["project_id"])

    def test_oversized_body_is_rejected(self):
        raw = b"x" * (1_048_577)
        environ = {
            "REQUEST_METHOD": "POST", "PATH_INFO": "/v1/projects",
            "QUERY_STRING": "", "CONTENT_LENGTH": str(len(raw)),
            "wsgi.input": io.BytesIO(raw),
            "HTTP_AUTHORIZATION": "Bearer unit-test-token",
        }
        captured = {}

        def start_response(status, headers):
            captured["status"] = status

        self.app(environ, start_response)
        self.assertEqual(captured["status"], "400 Bad Request")


    def test_copilot_session_is_bound_to_existing_project_and_lists_by_scope(self):
        class ScopedCopilot:
            def __init__(self):
                self.project_ids = []

            def respond(self, message, *, history=(), project_id=None):
                self.project_ids.append(project_id)
                return CopilotResponse("scoped", (), 1)

        copilot = ScopedCopilot()
        sessions = SCCCopilotSessionService(
            copilot=copilot, memory=CopilotMemoryStore(self.service.store.database)
        )
        self.app = create_app(
            self.service, "unit-test-token", copilot_sessions=sessions,
            principal_resolver=trusted_test_resolver,
        )
        _, project_a = self.request("POST", "/v1/projects", {"name": "Project A"})
        _, project_b = self.request("POST", "/v1/projects", {"name": "Project B"})

        created, session_a = self.request(
            "POST", "/v1/copilot/sessions",
            {"title": "A session", "project_id": project_a["project_id"]},
            principal="builder",
        )
        self.assertEqual(created["status"], "201 Created")
        self.assertEqual(session_a["project_id"], project_a["project_id"])

        missing, body = self.request(
            "POST", "/v1/copilot/sessions",
            {"title": "Unknown project", "project_id": "prj-does-not-exist"},
            principal="builder",
        )
        self.assertEqual(missing["status"], "404 Not Found")
        self.assertEqual(body["error"], "SCC project not found")

        _, session_b = self.request(
            "POST", "/v1/copilot/sessions",
            {"title": "B session", "project_id": project_b["project_id"]},
            principal="builder",
        )
        listed, sessions_a = self.request(
            "GET", "/v1/copilot/sessions", principal="builder",
            query="project_id=" + project_a["project_id"],
        )
        self.assertEqual(listed["status"], "200 OK")
        self.assertEqual([item["session_id"] for item in sessions_a],
                         [session_a["session_id"]])

        turn, response = self.request(
            "POST", "/v1/copilot/sessions/" + session_a["session_id"] + "/turn",
            {"message": "Stay in project A"}, principal="builder",
        )
        self.assertEqual(turn["status"], "200 OK")
        self.assertEqual(response["content"], "scoped")
        self.assertEqual(copilot.project_ids, [project_a["project_id"]])
        self.assertNotEqual(session_a["project_id"], session_b["project_id"])

    def test_copilot_session_rejects_non_string_project_id(self):
        class FakeCopilot:
            def respond(self, message, *, history=()):
                return CopilotResponse("unused", (), 1)

        sessions = SCCCopilotSessionService(
            copilot=FakeCopilot(), memory=CopilotMemoryStore(self.service.store.database)
        )
        self.app = create_app(
            self.service, "unit-test-token", copilot_sessions=sessions,
            principal_resolver=trusted_test_resolver,
        )
        result, body = self.request(
            "POST", "/v1/copilot/sessions",
            {"title": "Invalid scope", "project_id": 42}, principal="builder",
        )
        self.assertEqual(result["status"], "400 Bad Request")
        self.assertIn("project_id", body["error"])



    def _create_governed_intent(self, suffix="api"):
        _, project = self.request("POST", "/v1/projects", {"name": f"Governed {suffix}"})
        _, task = self.request("POST", "/v1/tasks", {
            "project_id": project["project_id"], "title": f"Task {suffix}"
        })
        _, objective = self.request("POST", "/v1/objectives", {
            "project_id": project["project_id"], "title": f"Objective {suffix}"
        })
        _, plan = self.request(
            "POST", f"/v1/objectives/{objective['objective_id']}/plans",
            {"tasks": [{"task_id": task["task_id"]}]},
        )
        published, _ = self.request(
            "POST", f"/v1/plan-revisions/{plan['plan_id']}/publish", {}
        )
        self.assertEqual(published["status"], "200 OK")
        motor_registry = MotorRegistry(self.service.store.database)
        motor_registry.register_motor(
            "motor-cayu-1", "cayu-opencode-ecc", created_by="test-bootstrap"
        )
        governance = ExecutionGovernanceStore(self.service.store.database)
        authorization = governance.authorize(
            project_id=project["project_id"],
            plan_id=plan["plan_id"],
            task_id=task["task_id"],
            principal_id="trusted-owner-1",
            motor_id="motor-cayu-1",
            decision="ALLOW",
            policy_version="test-v1",
            limits={},
            expires_at="2099-01-01T00:00:00+00:00",
            request_digest="a" * 64,
        )
        intent, created = governance.create_intent(
            authorization.authorization_id,
            idempotency_key=f"governed-{suffix}",
            request_digest="a" * 64,
            motor_id="motor-cayu-1",
        )
        self.assertTrue(created)
        return governance, project, task, authorization, intent

    def test_motor_registry_admin_api_requires_dedicated_permission(self):
        admin_app = create_app(
            self.service,
            "unit-test-token",
            principal_resolver=lambda _env: AuthenticatedPrincipal(
                "scc-admin-1", frozenset({"execution:motors:admin"}), "test-admin-issuer"
            ),
        )
        previous = self.app
        self.app = admin_app
        try:
            created, motor = self.request(
                "POST", "/v1/motors",
                {"motor_id": "motor-cayu-1", "motor_type": "cayu-opencode-ecc"},
                principal="scc-admin-1",
            )
            self.assertEqual(created["status"], "201 Created")
            self.assertEqual(motor["status"], "ACTIVE")

            bound, binding = self.request(
                "POST", "/v1/motor-bindings",
                {
                    "issuer": "test-worker-issuer",
                    "principal_id": "cayu-worker-1",
                    "motor_id": "motor-cayu-1",
                },
                principal="scc-admin-1",
            )
            self.assertEqual(bound["status"], "201 Created")
            self.assertEqual(binding["motor_id"], "motor-cayu-1")

            revoked, record = self.request(
                "POST", "/v1/motor-bindings/revoke",
                {
                    "issuer": "test-worker-issuer",
                    "principal_id": "cayu-worker-1",
                    "reason": "test credential rotation",
                },
                principal="scc-admin-1",
            )
            self.assertEqual(revoked["status"], "200 OK")
            self.assertEqual(record["status"], "REVOKED")
            with self.assertRaises(Exception):
                MotorRegistry(self.service.store.database).resolve(
                    "test-worker-issuer", "cayu-worker-1"
                )
        finally:
            self.app = previous

        self.app = create_app(
            self.service,
            "unit-test-token",
            principal_resolver=lambda _env: AuthenticatedPrincipal(
                "ordinary-dispatcher", frozenset({"execution:dispatch"}), "test-issuer"
            ),
        )
        denied, body = self.request(
            "POST", "/v1/motors",
            {"motor_id": "motor-forbidden", "motor_type": "opencode-ecc"},
            principal="ordinary-dispatcher",
        )
        self.assertEqual(denied["status"], "403 Forbidden")
        self.assertEqual(body["error"], "forbidden")

    def test_motor_dispatch_permit_consume_requires_bound_worker_and_exact_scope(self):
        from datetime import datetime, timedelta, timezone
        registry = MotorRegistry(self.service.store.database)
        registry.register_motor("permit-motor-1", "cayu-opencode-ecc", created_by="test")
        registry.register_motor("permit-motor-2", "opencode-ecc", created_by="test")
        registry.bind_principal(
            "permit-issuer", "cayu-worker", "permit-motor-1", created_by="test"
        )
        expiry = (datetime.now(timezone.utc) + timedelta(minutes=2)).isoformat()
        registry.issue_dispatch_permit(
            "permit-api-001", "intent-api-001", "permit-motor-1", "d" * 64,
            expires_at=expiry, created_by="scc-dispatcher",
        )
        worker_app = create_app(
            self.service, "unit-test-token",
            principal_resolver=lambda _env: AuthenticatedPrincipal(
                "cayu-worker", frozenset({"execution:worker"}),
                "permit-issuer", "permit-motor-1",
            ),
        )
        previous = self.app
        self.app = worker_app
        try:
            path = "/v1/motor-dispatch-permits/permit-api-001/consume"
            body = {
                "intent_id": "intent-api-001", "motor_id": "permit-motor-1",
                "request_digest": "d" * 64,
            }
            consumed, result = self.request("POST", path, body, principal="cayu-worker")
            self.assertEqual(consumed["status"], "200 OK")
            self.assertEqual(result["status"], "CONSUMED")
            repeated, retry = self.request("POST", path, body, principal="cayu-worker")
            self.assertEqual(repeated["status"], "200 OK")
            self.assertEqual(retry["status"], "CONSUMED")
            cross_motor, _ = self.request(
                "POST", path, dict(body, motor_id="permit-motor-2"),
                principal="cayu-worker",
            )
            self.assertEqual(cross_motor["status"], "403 Forbidden")
        finally:
            self.app = previous

        bearer_only = create_app(self.service, "unit-test-token")
        self.app = bearer_only
        try:
            denied, _ = self.request("POST", path, body)
            self.assertEqual(denied["status"], "403 Forbidden")
        finally:
            self.app = previous

    def test_execution_authorization_read_api_returns_minimal_record(self):
        _, project, task, authorization, _ = self._create_governed_intent("authorization")
        result, body = self.request(
            "GET", f"/v1/execution-authorizations/{authorization.authorization_id}"
        )
        self.assertEqual(result["status"], "200 OK")
        self.assertEqual(body["authorization_id"], authorization.authorization_id)
        self.assertEqual(body["project_id"], project["project_id"])
        self.assertEqual(body["task_id"], task["task_id"])
        self.assertEqual(body["decision"], "ALLOW")
        self.assertEqual(body["request_digest"], "a" * 64)
        self.assertNotIn("principal_id", body)
        self.assertNotIn("revocation_reason", body)

    def test_dispatch_intent_lifecycle_requires_authenticated_worker_identity(self):
        _, _, _, authorization, intent = self._create_governed_intent("fenced")
        path = f"/v1/execution-dispatch-intents/{intent.intent_id}"
        result, body = self.request("GET", path)
        self.assertEqual(result["status"], "200 OK")
        self.assertEqual(body["intent_id"], intent.intent_id)
        self.assertEqual(body["authorization_id"], authorization.authorization_id)
        self.assertEqual(body["state"], "PREPARED")

        claim_path = path + "/claim"
        claim_body = {"worker_id": "cayu-bridge-1", "lease_seconds": 60}

        # The service bearer alone cannot mutate lifecycle state.
        denied, response = self.request("POST", claim_path, claim_body)
        self.assertEqual(denied["status"], "403 Forbidden")
        self.assertEqual(response["error"], "forbidden")

        # All lifecycle mutation endpoints reject bearer-only callers.
        lifecycle_requests = [
            ("/claim-submission-recovery", {"worker_id": "cayu-bridge-1", "lease_seconds": 60}),
            ("/submission-started", {"worker_id": "cayu-bridge-1", "fencing_token": 1}),
            ("/runtime-submission", {
                "worker_id": "cayu-bridge-1", "fencing_token": 1,
                "runtime_name": "cayu", "runtime_execution_id": "unauthorized-task",
                "status": "QUEUED",
            }),
        ]
        for suffix, payload in lifecycle_requests:
            denied, response = self.request("POST", path + suffix, payload)
            self.assertEqual(denied["status"], "403 Forbidden")
            self.assertEqual(response["error"], "forbidden")

        registry = MotorRegistry(self.service.store.database)
        registry.register_motor("motor-cayu-1", "cayu-opencode-ecc", created_by="test-bootstrap")
        registry.register_motor("motor-opencode-2", "opencode-ecc", created_by="test-bootstrap")
        registry.bind_principal(
            "test-worker-issuer", "cayu-bridge-1", "motor-cayu-1",
            created_by="test-bootstrap",
        )
        registry.bind_principal(
            "other-worker-issuer", "cayu-bridge-1", "motor-opencode-2",
            created_by="test-bootstrap",
        )

        from unittest.mock import patch
        worker_app = create_app(
            self.service,
            "unit-test-token",
            principal_resolver=lambda environ: (
                AuthenticatedPrincipal(
                    environ["scc.authenticated_principal"],
                    frozenset({"execution:worker"}),
                    "test-worker-issuer",
                    "motor-cayu-1",
                ) if environ.get("scc.authenticated_principal") else None
            ),
        )
        previous = self.app
        self.app = worker_app
        try:
            # A different body identity cannot impersonate another worker.
            with patch.object(ExecutionGovernanceStore, "claim_intent") as claim:
                spoofed, response = self.request(
                    "POST", claim_path,
                    {"worker_id": "other-motor-worker", "lease_seconds": 60},
                )
                self.assertEqual(spoofed["status"], "403 Forbidden")
                self.assertEqual(response["error"], "forbidden")
                claim.assert_not_called()

            claimed, claim_response = self.request(
                "POST", claim_path, claim_body, principal="cayu-bridge-1"
            )
            self.assertEqual(claimed["status"], "200 OK")
            self.assertEqual(claim_response["state"], "CLAIMED")
            self.assertEqual(claim_response["claim_owner"], "cayu-bridge-1")
            self.assertEqual(claim_response["fencing_token"], 1)

            # A correctly authenticated worker from another motor is denied.
            cross_motor_app = create_app(
                self.service,
                "unit-test-token",
                principal_resolver=lambda _env: AuthenticatedPrincipal(
                    "cayu-bridge-1", frozenset({"execution:worker"}),
                    "other-worker-issuer", "motor-opencode-2",
                ),
            )
            self.app = cross_motor_app
            cross_motor, _ = self.request(
                "POST", claim_path, claim_body, principal="cayu-bridge-1"
            )
            self.assertEqual(cross_motor["status"], "403 Forbidden")

            self.app = worker_app
            # Trusted principal binding rejects a different authenticated worker.
            stale_start, _ = self.request(
                "POST", path + "/submission-started",
                {"worker_id": "cayu-bridge-1", "fencing_token": 1},
                principal="different-authenticated-worker",
            )
            self.assertEqual(stale_start["status"], "403 Forbidden")

            started_result, started = self.request(
                "POST", path + "/submission-started",
                {"worker_id": "cayu-bridge-1", "fencing_token": 1},
                principal="cayu-bridge-1",
            )
            self.assertEqual(started_result["status"], "200 OK")
            self.assertEqual(started["state"], "SUBMISSION_STARTED")

            stale_runtime, _ = self.request(
                "POST", path + "/runtime-submission",
                {
                    "worker_id": "cayu-bridge-1", "fencing_token": 1,
                    "runtime_name": "cayu", "runtime_execution_id": "stale-task",
                    "status": "QUEUED",
                },
                principal="different-authenticated-worker",
            )
            self.assertEqual(stale_runtime["status"], "403 Forbidden")

            runtime_result, recorded = self.request(
                "POST", path + "/runtime-submission",
                {
                    "worker_id": "cayu-bridge-1", "fencing_token": 1,
                    "runtime_name": "cayu", "runtime_execution_id": "cayu-task-001",
                    "status": "QUEUED",
                },
                principal="cayu-bridge-1",
            )
            self.assertEqual(runtime_result["status"], "200 OK")
            self.assertEqual(recorded["state"], "SUBMITTED")
            self.assertEqual(recorded["runtime_execution_id"], "cayu-task-001")
        finally:
            self.app = previous

    def test_dispatch_intent_lifecycle_requires_dedicated_worker_permission(self):
        _, _, _, _, intent = self._create_governed_intent("worker-permission")
        self.app = create_app(
            self.service,
            "unit-test-token",
            principal_resolver=lambda _env: AuthenticatedPrincipal(
                "cayu-bridge-1", frozenset({"execution:dispatch"}), "test-issuer"
            ),
        )
        denied, body = self.request(
            "POST", f"/v1/execution-dispatch-intents/{intent.intent_id}/claim",
            {"worker_id": "cayu-bridge-1", "lease_seconds": 60},
            principal="cayu-bridge-1",
        )
        self.assertEqual(denied["status"], "403 Forbidden")
        self.assertEqual(body["error"], "forbidden")

    def test_execution_dispatch_intent_machine_api_requires_bearer_token(self):
        result, body = self.request(
            "POST", "/v1/execution-dispatch-intents/intent-1/claim",
            {"worker_id": "worker-1", "lease_seconds": 60},
            token="invalid-token",
        )
        self.assertEqual(result["status"], "401 Unauthorized")
        self.assertEqual(body["error"], "unauthorized")

    def test_execution_authorization_read_api_returns_not_found_for_unknown_id(self):
        result, body = self.request(
            "GET", "/v1/execution-authorizations/auth-does-not-exist"
        )
        self.assertEqual(result["status"], "404 Not Found")
        self.assertIn("Authorization not found", body["error"])


    def _create_opportunity_dispatch_intent(self):
        _, project = self.request("POST", "/v1/projects", {"name": "Opportunity dispatch"})
        _, task = self.request("POST", "/v1/tasks", {
            "project_id": project["project_id"], "title": "Evaluate opportunity"
        })
        _, objective = self.request("POST", "/v1/objectives", {
            "project_id": project["project_id"], "title": "Opportunity plan"
        })
        _, plan = self.request(
            "POST", f"/v1/objectives/{objective['objective_id']}/plans",
            {"tasks": [{"task_id": task["task_id"]}]},
        )
        self.request("POST", f"/v1/plan-revisions/{plan['plan_id']}/publish", {})
        payload = {
            "project_id": project["project_id"],
            "plan_id": plan["plan_id"],
            "scc_task_id": task["task_id"],
            "request_id": "request-opportunity-1",
            "idea": "Evaluate a governed opportunity",
            "context": {"sector": "software"},
        }
        digest = opportunity_request_digest(**payload)
        governance = ExecutionGovernanceStore(self.service.store.database)
        authorization = governance.authorize(
            project_id=project["project_id"],
            plan_id=plan["plan_id"],
            task_id=task["task_id"],
            principal_id="trusted-owner-1",
            decision="ALLOW",
            policy_version="test-v1",
            limits={"max_tokens": 10000},
            expires_at="2099-01-01T00:00:00+00:00",
            request_digest=digest,
        )
        intent, _ = governance.create_intent(
            authorization.authorization_id,
            idempotency_key="opportunity-dispatch-1",
            request_digest=digest,
            motor_id="motor-cayu-1",
        )
        body = {
            **payload,
            "authorization_ref": authorization.authorization_id,
            "request_digest": digest,
        }
        return intent, body

    def test_opportunity_intent_dispatch_requires_execution_principal(self):
        intent, body = self._create_opportunity_dispatch_intent()
        path = f"/v1/execution-dispatch-intents/{intent.intent_id}/dispatch"

        # A valid service bearer alone is insufficient for a human-authorized dispatch.
        result, response = self.request("POST", path, body)
        self.assertEqual(result["status"], "403 Forbidden")
        self.assertEqual(response["error"], "forbidden")

        app = create_app(
            self.service,
            "unit-test-token",
            principal_resolver=lambda _env: AuthenticatedPrincipal(
                "viewer", frozenset({"copilot:use"}), "test-issuer"
            ),
        )
        previous = self.app
        self.app = app
        try:
            result, response = self.request("POST", path, body)
            self.assertEqual(result["status"], "403 Forbidden")
            self.assertEqual(response["error"], "forbidden")
        finally:
            self.app = previous

    def test_opportunity_intent_dispatch_calls_cayu_only_after_scope_and_digest_checks(self):
        from unittest.mock import patch

        intent, body = self._create_opportunity_dispatch_intent()
        path = f"/v1/execution-dispatch-intents/{intent.intent_id}/dispatch"
        app = create_app(
            self.service,
            "unit-test-token",
            principal_resolver=lambda _env: AuthenticatedPrincipal(
                "trusted-owner-1", frozenset({"execution:dispatch"}), "test-issuer"
            ),
        )
        previous = self.app
        self.app = app
        try:
            with patch("scc_core.api._submit_to_cayu") as submit:
                submit.return_value = {
                    "task_id": "cayu-task-001",
                    "dispatch_intent_ref": intent.intent_id,
                    "status": "SUBMITTED",
                }
                result, response = self.request("POST", path, body)
                self.assertEqual(result["status"], "202 Accepted")
                self.assertEqual(response["task_id"], "cayu-task-001")
                self.assertEqual(
                    submit.call_args.args[0]["dispatch_intent_ref"], intent.intent_id
                )
                reservation = BudgetLedger(self.service.store.database).get(intent.intent_id)
                self.assertEqual(reservation.state, "RESERVED")
                self.assertEqual(reservation.reserved_tokens, 10000)

            altered = dict(body, idea="Different content with old digest")
            with patch("scc_core.api._submit_to_cayu") as submit:
                result, response = self.request("POST", path, altered)
                self.assertEqual(result["status"], "403 Forbidden")
                self.assertEqual(response["error"], "forbidden")
                submit.assert_not_called()
        finally:
            self.app = previous


    def test_opportunity_reconciliation_endpoint_requires_dedicated_trusted_permission(self):
        intent, _body = self._create_opportunity_dispatch_intent()
        path = f"/v1/execution-dispatch-intents/{intent.intent_id}/reconcile"
        previous = self.app
        try:
            self.app = create_app(
                self.service,
                "unit-test-token",
                principal_resolver=lambda _env: AuthenticatedPrincipal(
                    "dispatcher-only", frozenset({"execution:dispatch"}), "test-issuer"
                ),
            )
            denied, body = self.request("POST", path, {})
            self.assertEqual(denied["status"], "403 Forbidden")
            self.assertEqual(body["error"], "forbidden")

            self.app = create_app(
                self.service,
                "unit-test-token",
                principal_resolver=lambda _env: AuthenticatedPrincipal(
                    "reconciler-1", frozenset({"execution:reconcile"}), "test-issuer"
                ),
            )
            unavailable, body = self.request("POST", path, {})
            self.assertEqual(unavailable["status"], "503 Service Unavailable")
            self.assertEqual(body["error"], "runtime_unavailable")
        finally:
            self.app = previous

    def test_builtin_workload_verifier_authenticates_and_binds_lifecycle_request(self):
        import os
        from unittest.mock import patch
        from scc_core.workload_auth import issue_workload_token

        _, _, _, _, intent = self._create_governed_intent("builtin-workload-auth")
        registry = MotorRegistry(self.service.store.database)
        registry.register_motor(
            "motor-cayu-1", "cayu-opencode-ecc", created_by="test-bootstrap"
        )
        registry.bind_principal(
            "test-workload-issuer", "cayu-worker-1", "motor-cayu-1",
            created_by="test-bootstrap",
        )
        secret = "unit-test-workload-secret-with-at-least-32-bytes"
        key_config = {
            "cayu-test-key": {
                "secret": secret,
                "issuer": "test-workload-issuer",
                "principal_id": "cayu-worker-1",
                "motor_id": "motor-cayu-1",
                "permissions": ["execution:worker"],
            }
        }
        token = issue_workload_token(
            key_id="cayu-test-key", secret=secret,
            issuer="test-workload-issuer", principal_id="cayu-worker-1",
            motor_id="motor-cayu-1",
        )
        path = f"/v1/execution-dispatch-intents/{intent.intent_id}/claim"
        payload = {"worker_id": "cayu-worker-1", "lease_seconds": 60}
        with patch.dict(os.environ, {
            "SCC_WORKLOAD_TOKEN_KEYS": json.dumps(key_config),
            "SCC_WORKLOAD_TOKEN_AUDIENCE": "scc-workload-api",
        }, clear=False):
            self.app = create_app(self.service, "unit-test-token")
            raw = json.dumps(payload).encode("utf-8")
            environ = {
                "REQUEST_METHOD": "POST", "PATH_INFO": path, "QUERY_STRING": "",
                "CONTENT_LENGTH": str(len(raw)), "wsgi.input": io.BytesIO(raw),
                "HTTP_AUTHORIZATION": "Bearer unit-test-token",
                "HTTP_X_SCC_WORKLOAD_TOKEN": token,
            }
            captured = {}
            def start_response(status, headers):
                captured["status"] = status
            response = b"".join(self.app(environ, start_response))
            self.assertEqual(captured["status"], "200 OK")
            self.assertEqual(json.loads(response)["claim_owner"], "cayu-worker-1")

            # The same signed credential cannot be replayed, even with the same body.
            raw = json.dumps(payload).encode("utf-8")
            replay_env = dict(environ)
            replay_env["wsgi.input"] = io.BytesIO(raw)
            replay_env["CONTENT_LENGTH"] = str(len(raw))
            replay = {}
            def replay_start(status, headers):
                replay["status"] = status
            replay_body = b"".join(self.app(replay_env, replay_start))
            self.assertEqual(replay["status"], "403 Forbidden")
            self.assertEqual(json.loads(replay_body)["error"], "forbidden")


if __name__ == "__main__":
    unittest.main()
