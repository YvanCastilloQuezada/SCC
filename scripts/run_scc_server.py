#!/usr/bin/env python3
from __future__ import annotations
import os
from pathlib import Path
from socketserver import ThreadingMixIn
from wsgiref.simple_server import WSGIServer, WSGIRequestHandler, make_server
from scc_core.api import create_app
from scc_core.identity import AuthenticatedPrincipal
from scc_core.runtime import RuntimeSubmission
from scc_core.service import SCCService
from scc_core.store import SQLiteStore

class NoopRuntime:
    runtime_name = "noop"
    def submit(self, request): return RuntimeSubmission("noop", "noop-exec", "QUEUED")
    def inspect(self, execution_id): return {"runtime_execution_id": execution_id, "status": "pending"}

class AllowAuthorizer:
    def authorize(self, **kwargs): return True

def _loopback_resolver(environ):
    remote = environ.get("REMOTE_ADDR", "")
    if remote not in {"127.0.0.1", "::1"}: return None
    principal_id = environ.get("scc.authenticated_principal", "local-tester")
    return AuthenticatedPrincipal(principal_id, frozenset({"copilot:use", "execution:dispatch"}), "local-loopback")

class ThreadingWSGIServer(ThreadingMixIn, WSGIServer):
    daemon_threads = True
    allow_reuse_address = True

def main():
    bearer = os.environ.get("SCC_BEARER_TOKEN", "").strip()
    if not bearer: raise SystemExit("SCC_BEARER_TOKEN is required")
    db_path = os.environ.get("SCC_DB_PATH", "/tmp/scc-phase-d/scc.sqlite3")
    host = os.environ.get("SCC_HOST", "127.0.0.1")
    port = int(os.environ.get("SCC_PORT", "8080"))
    
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    store = SQLiteStore(Path(db_path))
    service = SCCService(store, NoopRuntime(), AllowAuthorizer(), governed_dispatch=None)
    app = create_app(service, bearer, principal_resolver=_loopback_resolver)
    
    print(f"SCC listening on http://{host}:{port} (db={db_path}, threading=True)", flush=True)
    httpd = make_server(host, port, app, server_class=ThreadingWSGIServer, handler_class=WSGIRequestHandler)
    httpd.serve_forever()

if __name__ == "__main__":
    main()
