from __future__ import annotations

import io
import json
from unittest.mock import patch
import tempfile
import unittest
from pathlib import Path

from scc_core.copilot import ModelTurn
from scc_core.copilot_http import create_copilot_http_app, create_copilot_http_app_from_env
from scc_core.identity import AuthenticatedPrincipal
from scc_core.runtime import RuntimeSubmission
from scc_core.service import SCCService
from scc_core.store import SQLiteStore


class FakeModel:
    def complete(self, *, messages, tools):
        return ModelTurn(content="SCC Copilot conectado.")


class NoopRuntime:
    runtime_name = "test-noop"

    def submit(self, request):
        return RuntimeSubmission("test-noop", "exec-test", "QUEUED")

    def inspect(self, execution_id):
        return {"runtime_execution_id": execution_id, "status": "pending"}


def trusted_resolver(environ):
    subject = environ.get("test.verified_subject")
    if not isinstance(subject, str):
        return None
    return AuthenticatedPrincipal(
        subject, frozenset({"copilot:use"}), "unit-test-issuer"
    )


class CopilotHTTPCompositionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.database = Path(self.temp.name) / "scc.sqlite3"
        self.service = SCCService(SQLiteStore(self.database), NoopRuntime())

    def tearDown(self):
        self.temp.cleanup()

    def request(self, app, method, path, *, body=None, principal="user-a"):
        raw = b"" if body is None else json.dumps(body).encode("utf-8")
        environ = {
            "REQUEST_METHOD": method,
            "PATH_INFO": path,
            "QUERY_STRING": "",
            "CONTENT_LENGTH": str(len(raw)),
            "wsgi.input": io.BytesIO(raw),
            "HTTP_AUTHORIZATION": "Bearer test-service-token",
            "test.verified_subject": principal,
        }
        captured = {}

        def start_response(status, headers):
            captured["status"] = status

        payload = b"".join(app(environ, start_response))
        return captured["status"], json.loads(payload)

    def test_factory_composes_persistent_principal_scoped_copilot_http(self):
        app = create_copilot_http_app(
            self.service,
            "test-service-token",
            model=FakeModel(),
            principal_resolver=trusted_resolver,
        )

        status, session = self.request(
            app, "POST", "/v1/copilot/sessions", body={"title": "Integration"}
        )
        self.assertEqual(status, "201 Created")
        self.assertEqual(session["principal_id"], "user-a")

        status, response = self.request(
            app,
            "POST",
            f"/v1/copilot/sessions/{session['session_id']}/turn",
            body={"message": "Comprueba la conexión"},
        )
        self.assertEqual(status, "200 OK")
        self.assertEqual(response["content"], "SCC Copilot conectado.")

        foreign_status, foreign_body = self.request(
            app,
            "POST",
            f"/v1/copilot/sessions/{session['session_id']}/turn",
            body={"message": "Acceso cruzado"},
            principal="user-b",
        )
        self.assertEqual(foreign_status, "404 Not Found")
        self.assertEqual(foreign_body["error"], "Copilot session not found")

    def test_factory_rejects_in_memory_database(self):
        service = SCCService(SQLiteStore(":memory:"), NoopRuntime())
        with self.assertRaisesRegex(ValueError, "file-backed"):
            create_copilot_http_app(
                service,
                "test-service-token",
                model=FakeModel(),
                principal_resolver=trusted_resolver,
            )

    def test_factory_rejects_memory_store_outside_canonical_database(self):
        other_database = Path(self.temp.name) / "other.sqlite3"
        from scc_core.copilot_memory import CopilotMemoryStore

        with self.assertRaisesRegex(ValueError, "canonical SCC SQLite database"):
            create_copilot_http_app(
                self.service,
                "test-service-token",
                model=FakeModel(),
                principal_resolver=trusted_resolver,
                memory=CopilotMemoryStore(other_database),
            )


    def test_factory_builds_real_gateway_from_environment_without_preflight(self):
        environment = {
            "SCC_MODEL_BASE_URL": "http://127.0.0.1:8080/v1",
            "SCC_MODEL_NAME": "local-model",
            "SCC_MODEL_TIMEOUT_SECONDS": "7",
            "SCC_MODEL_MAX_TOKENS": "1024",
        }
        with patch.dict("os.environ", environment, clear=True):
            app = create_copilot_http_app_from_env(
                self.service,
                "test-service-token",
                principal_resolver=trusted_resolver,
                verify_model=False,
            )
        self.assertTrue(callable(app))


    def test_factory_composes_default_runtime_observability_provider(self):
        with patch(
            "scc_core.copilot_http.RuntimeObservabilityProvider"
        ) as provider_factory, patch(
            "scc_core.copilot_http.create_app",
            return_value="sentinel-app",
        ) as create_app:
            app = create_copilot_http_app(
                self.service,
                "test-service-token",
                model=FakeModel(),
                principal_resolver=trusted_resolver,
            )

        self.assertEqual(app, "sentinel-app")
        provider_factory.assert_called_once_with()
        self.assertIs(
            create_app.call_args.kwargs["runtime_observer"],
            provider_factory.return_value,
        )

    def test_factory_preserves_explicit_runtime_observer(self):
        observer = lambda _environ, _principal: {
            "schema_version": "1.0",
            "observations": [],
        }

        with patch(
            "scc_core.copilot_http.RuntimeObservabilityProvider"
        ) as provider_factory, patch(
            "scc_core.copilot_http.create_app",
            return_value="sentinel-app",
        ) as create_app:
            app = create_copilot_http_app(
                self.service,
                "test-service-token",
                model=FakeModel(),
                principal_resolver=trusted_resolver,
                runtime_observer=observer,
            )

        self.assertEqual(app, "sentinel-app")
        provider_factory.assert_not_called()
        self.assertIs(
            create_app.call_args.kwargs["runtime_observer"],
            observer,
        )



if __name__ == "__main__":
    unittest.main()
