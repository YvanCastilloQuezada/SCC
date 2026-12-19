"""LEGACY CAYU 0.27.0-era gateway retained for historical compatibility.

Do not launch this server for the CAYU 0.28.0 deployment. The canonical
native gateway is maintained in the separate SCC-CAYU repository.
"""

from __future__ import annotations

import asyncio
import json
import os
import stat
from pathlib import Path
from typing import Any

from cayu.tasks import TaskCreate, TaskCreationOperation, TaskTypeSpec
from cayu.tasks.operations import TaskCreationConflict, TaskCreationResultDeleted

PROTOCOL = "scc-cayu-ipc"
VERSION = 1
MAX_MESSAGE = 1_048_576


class GatewayError(Exception):
    pass


def _encode(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
        default=str,
    ).encode("utf-8")


def _status(task: Any) -> str:
    value = getattr(task.status, "value", task.status)
    return str(value)


def _declaration(task_type: str, agent_name: str) -> TaskTypeSpec:
    return TaskTypeSpec(
        name=task_type,
        description="Execute one task admitted and dispatched by SCC governance.",
        agent_name=agent_name,
        input_schema={
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "type": "object",
            "required": ["scc", "request"],
            "properties": {
                "scc": {
                    "type": "object",
                    "required": ["operation_id", "payload_digest"],
                    "properties": {
                        "operation_id": {"type": "string", "minLength": 1},
                        "project_id": {"type": ["string", "null"]},
                        "task_id": {"type": ["string", "null"]},
                        "actor_id": {"type": "string", "minLength": 1},
                        "action": {"type": "string", "minLength": 1},
                        "payload_digest": {"type": "string", "minLength": 1},
                    },
                    "additionalProperties": False,
                },
                "request": {"type": "object"},
            },
            "additionalProperties": False,
        },
    )


class CayuNativeIPCGateway:
    def __init__(self, task_store: Any):
        self.task_store = task_store
        self.task_type = os.environ.get("CAYU_SCC_TASK_TYPE", "scc.execute")
        self.agent_name = os.environ.get("CAYU_AGENT_NAME", "scc_executor")

    async def dispatch(self, request: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(request, dict):
            raise GatewayError("INVALID_REQUEST")

        if request.get("protocol") != PROTOCOL:
            raise GatewayError("INVALID_PROTOCOL")

        if request.get("version") != VERSION:
            raise GatewayError("UNSUPPORTED_VERSION")

        operation = request.get("operation")
        payload = request.get("payload")

        if not isinstance(payload, dict):
            raise GatewayError("INVALID_PAYLOAD")

        if operation == "submit_task":
            return await self.submit_task(payload)

        if operation == "inspect_task":
            return await self.inspect_task(payload)

        raise GatewayError("OPERATION_NOT_ALLOWED")

    async def submit_task(self, payload: dict[str, Any]) -> dict[str, Any]:
        operation_id = payload.get("operation_id")
        task_id = payload.get("task_id")
        request_body = payload.get("payload")

        if not isinstance(operation_id, str) or not operation_id.strip():
            raise GatewayError("INVALID_OPERATION_ID")

        if not isinstance(task_id, str) or not task_id.strip():
            raise GatewayError("INVALID_TASK_ID")

        if not isinstance(request_body, dict):
            raise GatewayError("INVALID_TASK_PAYLOAD")

        for field in ("actor_id", "action", "payload_digest"):
            value = payload.get(field)
            if not isinstance(value, str) or not value.strip():
                raise GatewayError("INVALID_SCC_" + field.upper())

        task_input = {
            "scc": {
                "operation_id": operation_id,
                "project_id": payload.get("project_id"),
                "task_id": task_id,
                "actor_id": payload["actor_id"],
                "action": payload["action"],
                "payload_digest": payload["payload_digest"],
            },
            "request": request_body,
        }

        declaration = _declaration(self.task_type, self.agent_name)

        task_request = TaskCreate(
            task_id=task_id,
            type=self.task_type,
            title="SCC governed execution",
            assigned_agent_name=self.agent_name,
            input=task_input,
            metadata={
                "source": "scc-native-ipc",
                "operation_id": operation_id,
            },
        )

        creation = TaskCreationOperation(
            operation_id=operation_id,
            declaration=declaration,
        )

        task = await self.task_store.create_task_operation(
            task_request,
            creation,
        )

        if task is None or task.id != task_id:
            raise GatewayError("TASK_IDENTITY_MISMATCH")

        return {
            "runtime_execution_id": task.id,
            "task_id": task.id,
            "status": _status(task),
        }

    async def inspect_task(self, payload: dict[str, Any]) -> dict[str, Any]:
        task_id = payload.get("runtime_execution_id")

        if not isinstance(task_id, str) or not task_id.strip():
            raise GatewayError("INVALID_RUNTIME_EXECUTION_ID")

        task = await self.task_store.load_task(task_id)

        if task is None:
            raise GatewayError("TASK_NOT_FOUND")

        task_input = task.input if isinstance(task.input, dict) else {}
        scc = task_input.get("scc", {})
        if not isinstance(scc, dict):
            scc = {}

        return {
            "id": task.id,
            "runtime_execution_id": task.id,
            "status": _status(task),
            "result": task.result,
            "error": task.error,
            "operation_id": scc.get("operation_id"),
            "scc": scc,
            "worker_id": task.worker_id,
            "claim_generation": task.claim_generation,
            "started_at": (
                task.started_at.isoformat() if task.started_at else None
            ),
            "completed_at": (
                task.completed_at.isoformat() if task.completed_at else None
            ),
        }


async def start_ipc_gateway(
    task_store: Any,
    socket_path: str,
) -> asyncio.AbstractServer:
    path = Path(socket_path)
    path.parent.mkdir(parents=True, exist_ok=True)

    if path.exists() or path.is_symlink():
        info = path.lstat()
        if not stat.S_ISSOCK(info.st_mode):
            raise RuntimeError("IPC path exists and is not a socket")
        if info.st_uid != os.getuid():
            raise RuntimeError("IPC socket belongs to another user")
        path.unlink()

    gateway = CayuNativeIPCGateway(task_store)

    async def handle(
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        try:
            raw = await asyncio.wait_for(reader.readline(), timeout=15.0)

            if not raw or len(raw) > MAX_MESSAGE:
                raise GatewayError("INVALID_OR_OVERSIZED_REQUEST")

            request = json.loads(raw.decode("utf-8"))
            result = await gateway.dispatch(request)

            envelope = {
                "protocol": PROTOCOL,
                "version": VERSION,
                "ok": True,
                "result": result,
            }

        except TaskCreationResultDeleted:
            code = "TASK_CREATION_RESULT_DELETED"
            envelope = {
                "protocol": PROTOCOL,
                "version": VERSION,
                "ok": False,
                "error_code": code,
            }

        except TaskCreationConflict:
            code = "TASK_CREATION_CONFLICT"
            envelope = {
                "protocol": PROTOCOL,
                "version": VERSION,
                "ok": False,
                "error_code": code,
            }

        except GatewayError as exc:
            code = str(exc)[:128] or "GATEWAY_ERROR"
            envelope = {
                "protocol": PROTOCOL,
                "version": VERSION,
                "ok": False,
                "error_code": code,
            }

        except Exception:
            code = "INTERNAL_ERROR"
            envelope = {
                "protocol": PROTOCOL,
                "version": VERSION,
                "ok": False,
                "error_code": code,
            }

        try:
            encoded = _encode(envelope) + b"\n"
            if len(encoded) > MAX_MESSAGE:
                encoded = _encode({
                    "protocol": PROTOCOL,
                    "version": VERSION,
                    "ok": False,
                    "error_code": "RESPONSE_TOO_LARGE",
                }) + b"\n"

            writer.write(encoded)
            await writer.drain()
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except OSError:
                pass

    server = await asyncio.start_unix_server(
        handle,
        path=str(path),
        limit=MAX_MESSAGE,
    )

    os.chmod(path, 0o600)
    return server


def remove_owned_socket(socket_path: str) -> None:
    path = Path(socket_path)
    try:
        info = path.lstat()
    except FileNotFoundError:
        return

    if stat.S_ISSOCK(info.st_mode) and info.st_uid == os.getuid():
        path.unlink()
