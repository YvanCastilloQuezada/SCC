"""Minimal authenticated WSGI API for SCC's canonical project/task/operation surface.

This module uses only the Python standard library. It deliberately exposes SCC,
not Cayu's API. Production deployment still requires TLS termination, secret
management, network restrictions, and a real identity/authorization provider.
"""

from __future__ import annotations

import hmac
import json
from dataclasses import asdict, is_dataclass
from enum import Enum
from typing import Any, Callable
from urllib.parse import parse_qs

from .errors import (
    AuthorizationError, ConflictError, InvalidTransitionError, NotFoundError,
    RuntimeUnavailableError, ValidationError,
)
from .identity import AuthenticatedPrincipal
from .models import OperationStatus, TaskStatus
from .planning import PlannedTask
from .project_director import ProjectDirectorStore
from .service import SCCService

_MAX_BODY_BYTES = 1_048_576
_COPILOT_USE_PERMISSION = "copilot:use"
_EXECUTION_DISPATCH_PERMISSION = "execution:dispatch"
_SYSTEM_OBSERVE_PERMISSION = "system:observe"


def _json_default(value: Any) -> Any:
    if isinstance(value, Enum):
        return value.value
    if is_dataclass(value):
        return asdict(value)
    raise TypeError(f"Cannot JSON encode {type(value).__name__}")


def create_app(
    service: SCCService,
    bearer_token: str,
    *,
    copilot_sessions=None,
    principal_resolver: Callable[[dict[str, Any]], AuthenticatedPrincipal | None] | None = None,
    runtime_observer: Callable[[dict[str, Any], AuthenticatedPrincipal], dict[str, Any]] | None = None,
) -> Callable:
    """Create a WSGI app protected by one constant-time checked bearer token.

    The token is an initial service boundary, not a multi-user identity system.
    Actor IDs in request bodies are correlation labels and MUST NOT be trusted
    as authenticated identity in a public deployment.
    """
    if not bearer_token or not bearer_token.strip():
        raise ValidationError("SCC API bearer token cannot be empty")

    director = ProjectDirectorStore(service.store.database)
    if principal_resolver is not None and not callable(principal_resolver):
        raise ValidationError("principal_resolver must be callable")
    if runtime_observer is not None and not callable(runtime_observer):
        raise ValidationError("runtime_observer must be callable")

    def app(environ: dict[str, Any], start_response: Callable):
        method = environ.get("REQUEST_METHOD", "GET").upper()
        path = environ.get("PATH_INFO", "/")
        supplied = environ.get("HTTP_AUTHORIZATION", "")
        expected = f"Bearer {bearer_token}"
        if not hmac.compare_digest(supplied, expected):
            return _respond(start_response, "401 Unauthorized", {"error": "unauthorized"})

        try:
            body = _read_json_body(environ) if method in {"POST", "PUT", "PATCH"} else {}
            query = parse_qs(environ.get("QUERY_STRING", ""), keep_blank_values=False)
            if method == "GET" and path == "/v1/system/runtime":
                if runtime_observer is None:
                    raise RuntimeUnavailableError(
                        "Runtime observer is not configured"
                    )
                if principal_resolver is None:
                    raise AuthorizationError(
                        "trusted principal resolver is required"
                    )
                principal = principal_resolver(environ)
                if not isinstance(principal, AuthenticatedPrincipal):
                    raise AuthorizationError(
                        "verified system observer principal is missing"
                    )
                if _SYSTEM_OBSERVE_PERMISSION not in principal.permissions:
                    raise AuthorizationError(
                        "principal lacks system observation permission"
                    )
                result = runtime_observer(environ, principal)
                if not isinstance(result, dict):
                    raise ValidationError(
                        "runtime observer must return a JSON object"
                    )
                status = "200 OK"
            elif path.startswith("/v1/copilot/"):
                if copilot_sessions is None:
                    raise RuntimeUnavailableError("Copilot session service is not configured")
                if principal_resolver is None:
                    raise AuthorizationError("trusted principal resolver is not configured")
                principal = principal_resolver(environ)
                if not isinstance(principal, AuthenticatedPrincipal):
                    raise AuthorizationError("verified principal is missing")
                if _COPILOT_USE_PERMISSION not in principal.permissions:
                    raise AuthorizationError("principal lacks Copilot permission")
                result, status = _copilot_route(
                    copilot_sessions, principal.principal_id, method, path, query, body
                )
            elif method == "POST" and path == "/v1/operations/dispatch":
                if principal_resolver is None:
                    raise AuthorizationError("trusted principal resolver is required for execution")
                principal = principal_resolver(environ)
                if not isinstance(principal, AuthenticatedPrincipal):
                    raise AuthorizationError("verified execution principal is missing")
                if _EXECUTION_DISPATCH_PERMISSION not in principal.permissions:
                    raise AuthorizationError("principal lacks execution dispatch permission")
                result, status = _route(
                    service, director, method, path, query, body, principal=principal
                )
            else:
                result, status = _route(service, director, method, path, query, body)
            return _respond(start_response, status, result)
        except NotFoundError as exc:
            return _respond(start_response, "404 Not Found", {"error": str(exc)})
        except (ValidationError, ValueError, json.JSONDecodeError) as exc:
            return _respond(start_response, "400 Bad Request", {"error": str(exc)})
        except ConflictError as exc:
            return _respond(start_response, "409 Conflict", {"error": str(exc)})
        except AuthorizationError:
            return _respond(start_response, "403 Forbidden", {"error": "forbidden"})
        except InvalidTransitionError as exc:
            return _respond(start_response, "409 Conflict", {"error": str(exc)})
        except RuntimeUnavailableError:
            return _respond(start_response, "503 Service Unavailable",
                            {"error": "runtime_unavailable"})
        except Exception:
            # Do not leak stack traces, request payloads, tokens, or provider data.
            return _respond(start_response, "500 Internal Server Error",
                            {"error": "internal_error"})

    return app


def _read_json_body(environ: dict[str, Any]) -> dict[str, Any]:
    raw_length = environ.get("CONTENT_LENGTH") or "0"
    try:
        length = int(raw_length)
    except ValueError:
        raise ValidationError("Invalid Content-Length") from None
    if length < 0 or length > _MAX_BODY_BYTES:
        raise ValidationError("Request body exceeds the 1 MiB limit")
    stream = environ["wsgi.input"]
    raw = stream.read(length)
    if len(raw) != length:
        raise ValidationError("Request body ended before Content-Length")
    if not raw:
        return {}
    try:
        value = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise ValidationError("Request body must be valid UTF-8 JSON") from None
    if not isinstance(value, dict):
        raise ValidationError("Request JSON body must be an object")
    return value


def _int_query(query: dict[str, list[str]], name: str, default: int) -> int:
    values = query.get(name)
    return default if not values else int(values[0])


def _copilot_route(copilot_sessions, principal_id: str, method: str, path: str,
                   query: dict[str, list[str]], body: dict[str, Any]):
    """Principal-scoped Copilot transport; identity comes only from trusted middleware."""
    if method == "POST" and path == "/v1/copilot/sessions":
        if set(body) - {"title", "project_id"}:
            raise ValidationError("unsupported Copilot session fields")
        title = body.get("title")
        if not isinstance(title, str):
            raise ValidationError("title must be a string")
        project_id = body.get("project_id")
        if project_id is not None and (
            not isinstance(project_id, str) or not project_id.strip()
            or len(project_id) > 128
        ):
            raise ValidationError("project_id must be a non-empty string")
        return copilot_sessions.create_session(
            principal_id=principal_id, title=title, project_id=project_id
        ), "201 Created"

    if method == "GET" and path == "/v1/copilot/sessions":
        project_values = query.get("project_id")
        project_id = project_values[0] if project_values else None
        if project_id is not None and (not project_id.strip() or len(project_id) > 128):
            raise ValidationError("project_id query parameter is invalid")
        return copilot_sessions.list_sessions(
            principal_id=principal_id, project_id=project_id,
            limit=_int_query(query, "limit", 50),
            offset=_int_query(query, "offset", 0),
        ), "200 OK"

    parts = path.strip("/").split("/")
    if len(parts) == 5 and parts[:3] == ["v1", "copilot", "sessions"]:
        session_id, action = parts[3], parts[4]
        if not session_id or len(session_id) > 128:
            raise ValidationError("session_id is invalid")
        if method == "POST" and action == "turn":
            if set(body) - {"message"}:
                raise ValidationError("unsupported Copilot turn fields")
            message = body.get("message")
            if not isinstance(message, str) or not message.strip():
                raise ValidationError("message must be a non-empty string")
            return copilot_sessions.respond(
                session_id=session_id, principal_id=principal_id,
                user_message=message,
            ), "200 OK"
        if method == "POST" and action == "archive":
            if body:
                raise ValidationError("archive request body must be empty")
            return copilot_sessions.archive_session(
                session_id=session_id, principal_id=principal_id,
            ), "200 OK"

    return {"error": "not_found"}, "404 Not Found"


def _route(service: SCCService, director: ProjectDirectorStore, method: str, path: str,
           query: dict[str, list[str]], body: dict[str, Any],
           *, principal: AuthenticatedPrincipal | None = None):
    if method == "GET" and path == "/health":
        return {"status": "ok", "service": "scc"}, "200 OK"

    if method == "GET" and path.startswith("/v1/projects/"):
        parts = path.strip("/").split("/")
        if (
            len(parts) == 4
            and parts[0] == "v1"
            and parts[1] == "projects"
            and parts[3] == "contradictions"
        ):
            from .project_memory_contradiction_review import (
                ProjectMemoryContradictionReviewQueue,
            )
            project_id = parts[2]
            status_values = query.get("status")
            status = status_values[0] if status_values else None
            queue = ProjectMemoryContradictionReviewQueue(service.store.database)
            total = queue.count_cases(project_id=project_id, status=status)
            limit = _int_query(query, "limit", 50)
            offset = _int_query(query, "offset", 0)
            items = queue.list_cases(
                project_id=project_id, status=status, limit=limit, offset=offset,
            )
            return {
                "project_id": project_id,
                "items": items,
                "pagination": {
                    "limit": limit, "offset": offset, "total": total,
                    "has_more": offset + len(items) < total,
                },
            }, "200 OK"
        if (
            len(parts) == 6
            and parts[0] == "v1"
            and parts[1] == "projects"
            and parts[3] == "contradictions"
            and parts[5] == "dossier"
        ):
            from .project_memory_contradiction_dossier import (
                ProjectMemoryContradictionDossier,
            )
            dossier = ProjectMemoryContradictionDossier(
                service.store.database
            ).get_dossier(project_id=parts[2], case_id=parts[4])
            return dossier, "200 OK"

    if method == "POST" and path == "/v1/projects":
        project = service.create_project(
            str(body.get("name", "")), str(body.get("description", ""))
        )
        return project, "201 Created"

    if method == "GET" and path == "/v1/projects":
        return service.store.list_projects(
            limit=_int_query(query, "limit", 100),
            offset=_int_query(query, "offset", 0),
        ), "200 OK"


    if method == "POST" and path == "/v1/objectives":
        return director.create_objective(
            str(body.get("project_id", "")), str(body.get("title", "")),
            str(body.get("description", "")),
        ), "201 Created"

    if method == "GET" and path == "/v1/objectives":
        project_id = query.get("project_id", [None])[0]
        if not project_id:
            raise ValidationError("project_id query parameter is required")
        return director.list_objectives(
            project_id, limit=_int_query(query, "limit", 100),
            offset=_int_query(query, "offset", 0),
        ), "200 OK"

    if method == "GET" and path.startswith("/v1/objectives/") and path.endswith("/plans"):
        parts = path.strip("/").split("/")
        if len(parts) == 4:
            return director.list_plan_revisions(
                parts[2], limit=_int_query(query, "limit", 100),
                offset=_int_query(query, "offset", 0),
            ), "200 OK"

    if method == "POST" and path.startswith("/v1/objectives/") and path.endswith("/plans"):
        parts = path.strip("/").split("/")
        if len(parts) == 4:
            raw_tasks = body.get("tasks")
            if not isinstance(raw_tasks, list):
                raise ValidationError("tasks must be a JSON array")
            planned = []
            for item in raw_tasks:
                if not isinstance(item, dict):
                    raise ValidationError("each task entry must be an object")
                dependencies = item.get("depends_on", [])
                if not isinstance(dependencies, list) or not all(
                    isinstance(value, str) for value in dependencies
                ):
                    raise ValidationError("depends_on must be an array of task IDs")
                planned.append(PlannedTask(
                    task_id=str(item.get("task_id", "")),
                    depends_on=tuple(dependencies),
                    priority=int(item.get("priority", 50)),
                ))
            return director.create_plan_revision(parts[2], planned), "201 Created"

    if method == "GET" and path.startswith("/v1/plan-revisions/"):
        parts = path.strip("/").split("/")
        if len(parts) == 4 and parts[3] == "tasks":
            return director.get_plan_tasks(parts[2]), "200 OK"
        if len(parts) == 2:
            return director.get_plan_revision(parts[1]), "200 OK"

    if method == "POST" and path.startswith("/v1/plan-revisions/") and path.endswith("/publish"):
        parts = path.strip("/").split("/")
        if len(parts) == 4 and parts[1] == "plan-revisions" and parts[3] == "publish":
            return director.publish_plan_revision(parts[2]), "200 OK"

    if method == "POST" and path == "/v1/tasks":
        task = service.create_task(
            project_id=str(body.get("project_id", "")),
            title=str(body.get("title", "")),
            description=str(body.get("description", "")),
            priority=int(body.get("priority", 50)),
        )
        return task, "201 Created"

    if method == "GET" and path == "/v1/tasks":
        raw_status = query.get("status", [None])[0]
        status = None if raw_status is None else TaskStatus(raw_status)
        return service.store.list_tasks(
            project_id=query.get("project_id", [None])[0],
            status=status,
            limit=_int_query(query, "limit", 100),
            offset=_int_query(query, "offset", 0),
        ), "200 OK"

    if method == "GET" and path == "/v1/operations":
        raw_status = query.get("status", [None])[0]
        status = None if raw_status is None else OperationStatus(raw_status)
        return service.store.list_operations(
            project_id=query.get("project_id", [None])[0],
            task_id=query.get("task_id", [None])[0],
            status=status,
            limit=_int_query(query, "limit", 100),
            offset=_int_query(query, "offset", 0),
        ), "200 OK"

    if method == "POST" and path == "/v1/operations/dispatch":
        if not isinstance(principal, AuthenticatedPrincipal):
            raise AuthorizationError("trusted execution principal is required")
        required = ("project_id", "plan_id", "task_id", "action", "idempotency_key")
        missing = [key for key in required if not body.get(key)]
        if missing:
            raise ValidationError(f"Missing required fields: {', '.join(missing)}")
        payload = body.get("payload", {})
        if not isinstance(payload, dict):
            raise ValidationError("payload must be a JSON object")
        operation = service.dispatch(
            project_id=body["project_id"],
            plan_id=body["plan_id"],
            task_id=body["task_id"],
            principal_id=principal.principal_id,
            action=body["action"],
            payload=payload,
            idempotency_key=body["idempotency_key"],
        )
        return operation, "202 Accepted"

    return {"error": "not_found"}, "404 Not Found"


def _respond(start_response: Callable, status: str, payload: Any):
    encoded = json.dumps(
        payload, default=_json_default, ensure_ascii=False,
        sort_keys=True, separators=(",", ":"),
    ).encode("utf-8")
    start_response(status, [
        ("Content-Type", "application/json; charset=utf-8"),
        ("Content-Length", str(len(encoded))),
        ("Cache-Control", "no-store"),
    ])
    return [encoded]
