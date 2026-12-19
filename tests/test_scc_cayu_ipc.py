from __future__ import annotations

import base64
import hashlib
import json
import socket
import threading

import pytest

from scc_core.cayu_ipc import CayuIPCTransport
from scc_core.errors import RuntimeUnavailableError


IDENTITY = {
    "project_id": "project-001",
    "operation_id": "operation-001",
    "task_id": "task-001",
    "actor_id": "principal-001",
    "action": "opportunity.evaluate",
    "payload_digest": "d" * 64,
}


def _serve_once(socket_path, response_builder, captured):
    errors = []
    ready = threading.Event()

    def run():
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
                server.bind(str(socket_path))
                server.listen(1)
                ready.set()
                connection, _ = server.accept()
                with connection:
                    data = bytearray()
                    while not data.endswith(b"\n"):
                        chunk = connection.recv(65536)
                        if not chunk:
                            break
                        data.extend(chunk)
                    request = json.loads(bytes(data).decode("utf-8").rstrip("\n"))
                    captured.append(request)
                    response = {
                        "protocol": "scc-cayu-ipc",
                        "version": 1,
                        "ok": True,
                        "result": response_builder(request),
                    }
                    connection.sendall(
                        json.dumps(
                            response,
                            ensure_ascii=False,
                            sort_keys=True,
                            separators=(",", ":"),
                        ).encode("utf-8") + b"\n"
                    )
        except Exception as exc:  # surfaced in the test thread
            errors.append(exc)
            ready.set()

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    assert ready.wait(2), "Unix test server did not become ready"
    return thread, errors


def test_inspect_task_sends_identity_resolved_from_scc_store(tmp_path):
    socket_path = tmp_path / "cayu.sock"
    captured = []

    def response(request):
        assert request["operation"] == "inspect_task"
        assert request["payload"] == {
            "runtime_execution_id": "runtime-001",
            **{key: IDENTITY[key] for key in ("project_id", "operation_id", "task_id", "actor_id")},
        }
        return {
            "id": "runtime-001",
            "runtime_execution_id": "runtime-001",
            **{key: IDENTITY[key] for key in ("project_id", "operation_id", "task_id", "actor_id")},
            "scc": dict(IDENTITY),
        }

    thread, errors = _serve_once(socket_path, response, captured)
    transport = CayuIPCTransport(
        socket_path=socket_path,
        identity_resolver=lambda runtime_id: IDENTITY if runtime_id == "runtime-001" else {},
    )

    result = transport.inspect_task("runtime-001")
    thread.join(2)

    assert not errors
    assert not thread.is_alive()
    assert result["scc"]["operation_id"] == IDENTITY["operation_id"]
    assert captured[0]["operation"] == "inspect_task"


def test_read_artifact_decodes_and_rechecks_exact_content_digest(tmp_path):
    socket_path = tmp_path / "cayu.sock"
    captured = []
    content = b'{"contract":"scc.opportunity.evaluation.v1"}'
    content_digest = hashlib.sha256(content).hexdigest()

    def response(request):
        assert request["operation"] == "read_artifact"
        assert request["payload"] == {
            "runtime_execution_id": "runtime-002",
            **{key: IDENTITY[key] for key in ("project_id", "operation_id", "task_id", "actor_id")},
            "artifact_id": "art_" + "1" * 32,
        }
        return {
            "runtime_execution_id": "runtime-002",
            **{key: IDENTITY[key] for key in ("project_id", "operation_id", "task_id", "actor_id")},
            "action": IDENTITY["action"],
            "payload_digest": IDENTITY["payload_digest"],
            "artifact_id": "art_" + "1" * 32,
            "size_bytes": len(content),
            "content_type": "application/json",
            "content_digest_sha256": content_digest,
            "dossier_digest_sha256": "a" * 64,
            "content_base64": base64.b64encode(content).decode("ascii"),
        }

    thread, errors = _serve_once(socket_path, response, captured)
    transport = CayuIPCTransport(
        socket_path=socket_path,
        identity_resolver=lambda runtime_id: IDENTITY,
    )

    result = transport.read_artifact("runtime-002", "art_" + "1" * 32)
    thread.join(2)

    assert not errors
    assert not thread.is_alive()
    assert result["content_bytes"] == content
    assert result["content_digest_sha256"] == content_digest


def test_inspection_fails_closed_without_persisted_identity_resolver(tmp_path):
    transport = CayuIPCTransport(socket_path=tmp_path / "missing.sock")

    with pytest.raises(RuntimeUnavailableError, match="persisted identity resolver"):
        transport.inspect_task("runtime-003")


def test_health_checks_native_cayu_opportunity_contract(tmp_path):
    socket_path = tmp_path / "cayu.sock"
    captured = []

    def response(request):
        assert request["operation"] == "health"
        assert request["payload"] == {}
        return {
            "status": "ok",
            "task_type": "scc.opportunity.evaluate",
            "operations": ["health", "submit_task", "inspect_task", "read_artifact"],
            "gpu_models": {
                "gpu3060": "gemma-12b",
                "gpu_a400": "gemma-e2b",
            },
        }

    thread, errors = _serve_once(socket_path, response, captured)
    transport = CayuIPCTransport(socket_path=socket_path)
    result = transport.health()
    thread.join(2)

    assert not errors
    assert not thread.is_alive()
    assert result["status"] == "ok"
