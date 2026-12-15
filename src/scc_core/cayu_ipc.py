"""Bounded local IPC transport to the native Cayu process.

The SCC process does not import Cayu or reconstruct Cayu event authority.
The Cayu-side gateway owns all native API calls and verification.
"""
from __future__ import annotations

import json
import os
import socket
import stat
from pathlib import Path
from typing import Any

from .errors import RuntimeUnavailableError, ValidationError


class CayuIPCTransport:
    """Unix-domain-socket transport for the SCC/Cayu local process boundary.

    Wire protocol: one UTF-8 JSON request followed by one JSON response,
    each terminated by a newline. The Cayu gateway must enforce the same
    size limits and expose only the allowlisted operations.
    """

    def __init__(
        self,
        *,
        socket_path: str | os.PathLike[str],
        timeout_seconds: float = 15.0,
        max_request_bytes: int = 1_048_576,
        max_response_bytes: int = 1_048_576,
    ) -> None:
        path = Path(socket_path).expanduser()
        if not path.is_absolute():
            raise ValidationError("Cayu IPC socket_path must be absolute")
        if timeout_seconds <= 0:
            raise ValidationError("Cayu IPC timeout_seconds must be positive")
        if not 1 <= max_request_bytes <= 16_777_216:
            raise ValidationError("Cayu IPC max_request_bytes is outside bounds")
        if not 1 <= max_response_bytes <= 16_777_216:
            raise ValidationError("Cayu IPC max_response_bytes is outside bounds")

        self._socket_path = path
        self._timeout = float(timeout_seconds)
        self._max_request = max_request_bytes
        self._max_response = max_response_bytes

    @property
    def socket_path(self) -> str:
        return str(self._socket_path)

    def _validate_socket(self) -> None:
        try:
            info = self._socket_path.lstat()
        except FileNotFoundError:
            raise RuntimeUnavailableError(
                "Cayu native IPC socket is not available"
            ) from None
        except OSError as exc:
            raise RuntimeUnavailableError(
                f"Cayu IPC socket inspection failed: {type(exc).__name__}"
            ) from None

        if not stat.S_ISSOCK(info.st_mode):
            raise RuntimeUnavailableError(
                "Cayu IPC path exists but is not a Unix socket"
            )
        if info.st_uid != os.getuid():
            raise RuntimeUnavailableError(
                "Cayu IPC socket is not owned by the SCC process user"
            )

    def _call(self, operation: str, payload: dict[str, Any]) -> dict[str, Any]:
        if operation not in {"submit_task", "inspect_task"}:
            raise ValidationError("Unsupported Cayu IPC operation")
        if not isinstance(payload, dict):
            raise ValidationError("Cayu IPC payload must be an object")

        request = {
            "protocol": "scc-cayu-ipc",
            "version": 1,
            "operation": operation,
            "payload": payload,
        }
        try:
            encoded = (
                json.dumps(
                    request,
                    sort_keys=True,
                    separators=(",", ":"),
                    ensure_ascii=False,
                    allow_nan=False,
                ).encode("utf-8")
                + b"\n"
            )
        except (TypeError, ValueError):
            raise ValidationError("Cayu IPC payload is not valid JSON data") from None

        if len(encoded) > self._max_request:
            raise ValidationError("Cayu IPC request exceeds configured byte limit")

        self._validate_socket()
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
                client.settimeout(self._timeout)
                client.connect(str(self._socket_path))
                client.sendall(encoded)
                client.shutdown(socket.SHUT_WR)

                chunks: list[bytes] = []
                total = 0
                while True:
                    chunk = client.recv(min(65536, self._max_response + 1 - total))
                    if not chunk:
                        break
                    chunks.append(chunk)
                    total += len(chunk)
                    if total > self._max_response:
                        raise RuntimeUnavailableError(
                            "Cayu IPC response exceeded configured byte limit"
                        )
        except RuntimeUnavailableError:
            raise
        except (OSError, TimeoutError) as exc:
            raise RuntimeUnavailableError(
                f"Cayu IPC transport failed: {type(exc).__name__}"
            ) from None

        raw = b"".join(chunks)
        if not raw.endswith(b"\n"):
            raise RuntimeUnavailableError("Cayu IPC response is incomplete")
        try:
            response = json.loads(raw[:-1].decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise RuntimeUnavailableError("Cayu IPC response is invalid JSON") from None

        if not isinstance(response, dict):
            raise RuntimeUnavailableError("Cayu IPC response must be an object")
        if response.get("protocol") != "scc-cayu-ipc" or response.get("version") != 1:
            raise RuntimeUnavailableError("Cayu IPC protocol identity mismatch")
        if response.get("ok") is not True:
            code = response.get("error_code")
            if not isinstance(code, str) or not code:
                code = "NATIVE_GATEWAY_ERROR"
            raise RuntimeUnavailableError(f"Cayu native gateway rejected request: {code}")

        result = response.get("result")
        if not isinstance(result, dict):
            raise RuntimeUnavailableError("Cayu IPC result must be an object")
        return result

    def submit_task(self, payload: dict[str, Any]) -> dict[str, Any]:
        operation_id = payload.get("operation_id")
        if not isinstance(operation_id, str) or not operation_id.strip():
            raise ValidationError("Cayu task submission requires operation_id")
        result = self._call("submit_task", payload)
        execution_id = result.get("runtime_execution_id")
        status = result.get("status")
        if not isinstance(execution_id, str) or not execution_id.strip():
            raise RuntimeUnavailableError("Cayu native response omitted execution identity")
        if not isinstance(status, str) or not status.strip():
            raise RuntimeUnavailableError("Cayu native response omitted task status")
        return result

    def inspect_task(self, runtime_execution_id: str) -> dict[str, Any]:
        if not isinstance(runtime_execution_id, str) or not runtime_execution_id.strip():
            raise ValidationError("runtime_execution_id cannot be empty")
        result = self._call(
            "inspect_task",
            {"runtime_execution_id": runtime_execution_id},
        )
        returned_id = result.get("id") or result.get("runtime_execution_id")
        if returned_id != runtime_execution_id:
            raise RuntimeUnavailableError("Cayu native response identity mismatch")
        return result
