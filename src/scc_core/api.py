"""Minimal authenticated WSGI API for SCC's canonical project/task/operation surface.

This module uses only the Python standard library. It deliberately exposes SCC,
not Cayu's API. Production deployment still requires TLS termination, secret
management, network restrictions, and a real identity/authorization provider.
"""

from __future__ import annotations

import hmac
import json
from dataclasses import asdict, is_dataclass
from pathlib import Path
from enum import Enum
from typing import Any, Callable
from urllib.parse import parse_qs

from .identity import AuthenticatedPrincipal
from .motor_registry import MotorRegistry
from .errors import (
    AuthorizationError, ConflictError, InvalidTransitionError, NotFoundError,
    RuntimeUnavailableError, ValidationError,
)
from .execution_governance import opportunity_request_digest
from .models import OperationStatus, TaskStatus
from .planning import PlannedTask
from .project_access import ProjectAccessStore
from .project_director import ProjectDirectorStore
from .project_context_snapshot import ProjectContextSnapshotBuilder
from .project_context_snapshot_store import ProjectContextSnapshotStore
from .service import SCCService

_MAX_BODY_BYTES = 1_048_576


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
    execution_authorization_ref_resolver: Callable[[dict[str, Any]], str | None] | None = None,
    motor_registry: MotorRegistry | None = None,
) -> Callable:
    """Create an authenticated SCC WSGI API with project-scoped authorization."""
    if not bearer_token or not bearer_token.strip():
        raise ValidationError("SCC API bearer token cannot be empty")
    director = ProjectDirectorStore(service.store.database)
    access = ProjectAccessStore(service.store.database)
    if motor_registry is not None:
        if not isinstance(motor_registry, MotorRegistry):
            raise ValidationError("motor_registry must be an SCC MotorRegistry")
        if Path(motor_registry.database).resolve() != Path(service.store.database).resolve():
            raise ValidationError("MotorRegistry must share SCC's canonical governance database")
    if principal_resolver is not None and not callable(principal_resolver):
        raise ValidationError("principal_resolver must be callable")
    if (execution_authorization_ref_resolver is not None
            and not callable(execution_authorization_ref_resolver)):
        raise ValidationError("execution_authorization_ref_resolver must be callable")

    def resolve(environ: dict[str, Any], permission: str) -> AuthenticatedPrincipal:
        if principal_resolver is None:
            raise AuthorizationError("trusted principal resolver is required")
        principal = principal_resolver(environ)
        if not isinstance(principal, AuthenticatedPrincipal):
            raise AuthorizationError("verified principal is missing")
        if permission not in principal.permissions:
            raise AuthorizationError("principal lacks required permission")
        return principal

    def app(environ: dict[str, Any], start_response: Callable):
        method = environ.get("REQUEST_METHOD", "GET").upper()
        path = environ.get("PATH_INFO", "/")
        supplied = environ.get("HTTP_AUTHORIZATION", "")
        if not hmac.compare_digest(supplied, f"Bearer {bearer_token}"):
            return _respond(start_response, "401 Unauthorized", {"error": "unauthorized"})
        try:
            body = _read_json_body(environ) if method in {"POST", "PUT", "PATCH"} else {}
            query = parse_qs(environ.get("QUERY_STRING", ""), keep_blank_values=False)

            if path.startswith("/v1/operations/snapshots"):
                if method == "POST" and path == "/v1/operations/snapshots":
                    principal = resolve(environ, "execution:prepare")
                    project_id = _require_project_id(body.get("project_id"))
                    access.require_access(project_id=project_id, principal_id=principal.principal_id, minimum_role="EDITOR")
                    required = ("plan_id", "task_id", "action", "idempotency_key", "snapshot_request")
                    missing = [key for key in required if not body.get(key)]
                    if missing:
                        raise ValidationError("Missing required fields: " + ", ".join(missing))
                    if body["action"] != "opportunity.evaluate":
                        raise ValidationError("Snapshot v1 supports opportunity.evaluate only")
                    request = body["snapshot_request"]
                    if not isinstance(request, dict) or set(request) - {"baseline_id", "objective_id", "request_id", "idea", "expires_in_seconds"}:
                        raise ValidationError("snapshot_request is invalid")
                    for key in ("baseline_id", "objective_id", "request_id", "idea"):
                        if not isinstance(request.get(key), str) or not request[key].strip():
                            raise ValidationError("snapshot_request requires " + key)
                    snapshot_store = ProjectContextSnapshotStore(service.store.database)
                    existing = snapshot_store.get_by_idempotency_key(
                        project_id=project_id, principal_id=principal.principal_id,
                        idempotency_key=body["idempotency_key"],
                    )
                    if existing is not None:
                        same_request = (
                            existing["project"]["plan_id"] == body["plan_id"]
                            and existing["request"]["task_id"] == body["task_id"]
                            and existing["request"]["action"] == body["action"]
                            and existing["request"]["idempotency_key"] == body["idempotency_key"]
                            and existing["request"]["request_id"] == request["request_id"]
                            and existing["project"]["objective_id"] == request["objective_id"]
                            and existing["project"]["baseline_id"] == request["baseline_id"]
                            and existing["goal"]["idea"] == request["idea"].strip()
                        )
                        if not same_request:
                            raise ConflictError("idempotency key reused with a different Snapshot request")
                        result, status = existing, "200 OK"
                    else:
                        snapshot = ProjectContextSnapshotBuilder(service.store.database).build(
                            project_id=project_id, objective_id=request["objective_id"],
                            plan_id=body["plan_id"], task_id=body["task_id"],
                            principal_id=principal.principal_id, action=body["action"],
                            idempotency_key=body["idempotency_key"], baseline_id=request["baseline_id"],
                            request_id=request["request_id"], idea=request["idea"],
                            expires_in_seconds=request.get("expires_in_seconds", 900),
                        )
                        result, status = snapshot_store.save(snapshot), "201 Created"
                elif method == "GET" and len(path.strip("/").split("/")) == 4:
                    principal = resolve(environ, "execution:read")
                    parts = path.strip("/").split("/")
                    snapshot_id = parts[3]
                    project_id = _require_project_id(query.get("project_id", [None])[0])
                    access.require_access(project_id=project_id, principal_id=principal.principal_id, minimum_role="VIEWER")
                    result, status = ProjectContextSnapshotStore(service.store.database).get_for_project(
                        snapshot_id=snapshot_id, project_id=project_id
                    ), "200 OK"
                elif method == "POST" and len(path.strip("/").split("/")) == 5 and path.endswith("/authorize"):
                    principal = resolve(environ, "execution:approve")
                    parts = path.strip("/").split("/")
                    snapshot_id = parts[3]
                    project_id = _require_project_id(body.get("project_id"))
                    access.require_access(project_id=project_id, principal_id=principal.principal_id, minimum_role="OWNER")
                    if set(body) - {"project_id", "decision", "policy_version", "motor_id"}:
                        raise ValidationError("unsupported authorization fields")
                    if body.get("decision") != "ALLOW":
                        raise ValidationError("explicit ALLOW decision is required for this endpoint")
                    snapshot = ProjectContextSnapshotStore(service.store.database).get_for_project(
                        snapshot_id=snapshot_id, project_id=project_id
                    )
                    execution_principal_id = snapshot["request"]["principal_id"]
                    if not isinstance(execution_principal_id, str) or not execution_principal_id.strip():
                        raise AuthorizationError("Snapshot has no valid execution principal")
                    coordinator = getattr(service, "governed_dispatch", None)
                    governance = getattr(coordinator, "governance", None)
                    if not callable(getattr(governance, "authorize", None)):
                        raise RuntimeUnavailableError("SCC ExecutionGovernanceStore is not configured")
                    context = {
                        "snapshot_id": snapshot["snapshot_id"],
                        "snapshot_digest": snapshot["snapshot_digest"],
                        "contract_version": snapshot["contract_version"],
                        "baseline_approval_ref": snapshot["request"]["baseline_approval_ref"],
                        "context_items": snapshot["context_items"],
                    }
                    digest = opportunity_request_digest(
                        project_id=project_id, plan_id=snapshot["project"]["plan_id"],
                        scc_task_id=snapshot["request"]["task_id"],
                        request_id=snapshot["request"]["request_id"],
                        idea=snapshot["goal"]["idea"], context=context,
                    )
                    policy_version = body.get("policy_version")
                    if not isinstance(policy_version, str) or not policy_version.strip():
                        raise ValidationError("policy_version is required")
                    approved_motor_id = body.get("motor_id")
                    if not isinstance(motor_registry, MotorRegistry):
                        raise RuntimeUnavailableError("SCC workload-to-motor registry is not configured")
                    motor_registry.require_active_motor(approved_motor_id)
                    authorization = governance.authorize(
                        project_id=project_id, plan_id=snapshot["project"]["plan_id"],
                        task_id=snapshot["request"]["task_id"], principal_id=execution_principal_id,
                        decision="ALLOW", policy_version=policy_version.strip(),
                        approved_by=principal.principal_id,
                        limits={
                            "max_tokens": snapshot["budget"]["max_tokens"],
                            "max_cost_microunits": snapshot["budget"]["max_cost_microunits"],
                            "deadline_at": snapshot["budget"]["deadline"],
                            "allowed_actions": [snapshot["request"]["action"]],
                            "allowed_motor_ids": [approved_motor_id],
                        }, expires_at=snapshot["expires_at"], request_digest=digest,
                    )
                    result, status = authorization, "201 Created"
                else:
                    raise NotFoundError("Snapshot route not found")
            elif method == "GET" and (
                path.startswith("/v1/execution-authorizations/")
                or path.startswith("/v1/execution-dispatch-intents/")
            ):
                resolve(environ, "execution:read")
                parts = path.strip("/").split("/")
                if len(parts) != 3 or not parts[2]:
                    raise NotFoundError("Execution governance record not found")
                coordinator = getattr(service, "governed_dispatch", None)
                governance = getattr(coordinator, "governance", None)
                if governance is None:
                    raise RuntimeUnavailableError("SCC execution governance is not configured")
                if parts[1] == "execution-authorizations":
                    result, status = governance.get_authorization(parts[2]), "200 OK"
                else:
                    result, status = governance.get_intent(parts[2]), "200 OK"
            elif path.startswith("/v1/copilot/"):
                principal = resolve(environ, "copilot:use")
                if method == "POST" and path == "/v1/copilot/sessions":
                    requested_project = body.get("project_id")
                    if requested_project is not None:
                        requested_project = _require_project_id(requested_project)
                        access.require_project_exists(project_id=requested_project)
                        access.require_access(
                            project_id=requested_project,
                            principal_id=principal.principal_id,
                        )
                elif method == "GET" and path == "/v1/copilot/sessions":
                    requested_values = query.get("project_id")
                    if requested_values:
                        requested_project = _require_project_id(requested_values[0])
                        access.require_project_exists(project_id=requested_project)
                        access.require_access(
                            project_id=requested_project,
                            principal_id=principal.principal_id,
                        )
                if copilot_sessions is None:
                    raise RuntimeUnavailableError("Copilot session service is not configured")
                result, status = _copilot_route(
                    copilot_sessions, access, principal, method, path, query, body
                )
            elif method == "POST" and path == "/v1/projects" and principal_resolver is not None:
                principal = resolve(environ, "project:create")
                project = access.create_project_with_owner(
                    name=body.get("name", ""),
                    description=body.get("description", ""),
                    owner_principal_id=principal.principal_id,
                )
                result, status = project, "201 Created"
            elif method == "POST" and path == "/v1/operations/dispatch":
                principal = resolve(environ, "execution:dispatch")
                project_id = _require_project_id(body.get("project_id"))
                access.require_access(project_id=project_id,
                                      principal_id=principal.principal_id,
                                      minimum_role="EDITOR")
                result, status = _route(
                    service, director, method, path, query, body, principal=principal,
                    motor_registry=motor_registry,
                    execution_authorization_ref_resolver=execution_authorization_ref_resolver,
                )
            elif _is_project_scoped_route(method, path, query, body):
                if principal_resolver is None:
                    # The bearer token is a trusted internal service boundary.
                    # End-user deployments must configure principal_resolver to enable ACL checks.
                    result, status = _route(service, director, method, path, query, body)
                else:
                    required_permission = _project_route_permission(method, path)
                    principal = resolve(environ, required_permission)
                    project_id = _resolve_route_project(
                        method, path, query, body, director
                    )
                    minimum_role = (
                        "ADMIN" if path.startswith("/v1/project-baselines/") and path.endswith("/approve")
                        else "EDITOR" if method in {"POST", "PUT", "PATCH"}
                        else "VIEWER"
                    )
                    access.require_access(
                        project_id=project_id,
                        principal_id=principal.principal_id,
                        minimum_role=minimum_role,
                    )
                    result, status = _route(
                        service, director, method, path, query, body, principal=principal
                    )
            elif _is_project_collection_route(path, method):
                if principal_resolver is None:
                    result, status = _route(service, director, method, path, query, body)
                else:
                    raise AuthorizationError("explicit project scope is required")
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
            return _respond(start_response, "500 Internal Server Error",
                            {"error": "internal_error"})
    return app


def _require_project_id(value: Any) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 128:
        raise ValidationError("project_id is required")
    return value


def _is_project_collection_route(path: str, method: str) -> bool:
    if method == "GET" and path in {
        "/v1/projects", "/v1/tasks", "/v1/operations", "/v1/objectives"
    }:
        return True
    if path.startswith("/v1/plan-revisions/") or path.startswith("/v1/objectives/"):
        return True
    return False


def _is_project_scoped_route(method: str, path: str,
                             query: dict[str, list[str]], body: dict[str, Any]) -> bool:
    if path == "/v1/objectives" and method == "POST":
        return True
    if path == "/v1/objectives" and method == "GET" and query.get("project_id"):
        return True
    if path.startswith("/v1/objectives/") and path.endswith("/plans"):
        return True
    if path.startswith("/v1/plan-revisions/"):
        return True
    if path == "/v1/tasks" and method == "POST":
        return True
    if path == "/v1/tasks" and method == "GET" and query.get("project_id"):
        return True
    if path == "/v1/operations" and method == "GET" and query.get("project_id"):
        return True
    if path.startswith("/v1/projects/") and method == "GET":
        return True
    if method == "POST" and path.startswith("/v1/projects/") and path.endswith("/baselines"):
        return True
    if method == "POST" and path.startswith("/v1/project-baselines/") and path.endswith("/approve"):
        return True
    return False



def _resolve_execution_authorization_ref(
    resolver: Callable[[dict[str, Any]], str | None] | None,
    context: dict[str, Any],
) -> str:
    """Resolve an existing SCC execution-authorization reference for this snapshot.

    The resolver is a trusted server-side lookup into SCC's durable
    ExecutionGovernanceStore. It must return an already-issued authorization
    bound to the exact project, plan, task, principal, action and approved
    request. It must not create a new ALLOW decision or delegate authority to
    CAYU. CAYU's own ToolCallPreauthorizationStore remains a separate,
    per-task/per-tool-call control used only when an execution invokes tools.
    The resolver must be idempotent for the same idempotency_key and
    snapshot_digest.
    """

    if resolver is None:
        raise RuntimeUnavailableError(
            "CAYU ExecutionGovernanceStore preauthorization resolver is not configured"
        )
    reference = resolver(context)
    if (
        not isinstance(reference, str)
        or not reference.strip()
        or len(reference.strip()) > 512
        or any(ord(ch) < 32 or ord(ch) == 127 for ch in reference)
    ):
        raise AuthorizationError("CAYU execution preauthorization was not issued")
    return reference.strip()


def _project_route_permission(method: str, path: str) -> str:
    if method == "POST" and path.startswith("/v1/project-baselines/") and path.endswith("/approve"):
        return "project:admin"
    if method in {"POST", "PUT", "PATCH"}:
        return "project:edit"
    return "copilot:use"


def _resolve_route_project(method: str, path: str,
                           query: dict[str, list[str]], body: dict[str, Any],
                           director: ProjectDirectorStore) -> str:
    if path == "/v1/objectives":
        value = body.get("project_id") if method == "POST" else query.get("project_id", [None])[0]
        return _require_project_id(value)
    if path.startswith("/v1/objectives/") and path.endswith("/plans"):
        parts = path.strip("/").split("/")
        if len(parts) != 4:
            raise ValidationError("invalid objective plan route")
        return director.get_objective(parts[2]).project_id
    if path.startswith("/v1/plan-revisions/"):
        parts = path.strip("/").split("/")
        if len(parts) == 3:
            return director.get_plan_revision(parts[2]).project_id
        if len(parts) == 4 and parts[3] in {"tasks", "publish"}:
            return director.get_plan_revision(parts[2]).project_id
        raise ValidationError("invalid plan revision route")
    if path in {"/v1/tasks", "/v1/operations"}:
        value = body.get("project_id") if method != "GET" else query.get("project_id", [None])[0]
        return _require_project_id(value)
    if path.startswith("/v1/projects/"):
        parts = path.strip("/").split("/")
        if len(parts) >= 3:
            return _require_project_id(parts[2])
    if path.startswith("/v1/project-baselines/"):
        parts = path.strip("/").split("/")
        if len(parts) == 4 and parts[3] == "approve":
            return director.get_baseline_project_id(parts[2])
    raise ValidationError("project scope is required")


def _copilot_route(sessions, access: ProjectAccessStore, principal: AuthenticatedPrincipal,
                   method: str, path: str, query: dict[str, list[str]],
                   body: dict[str, Any]):
    principal_id = principal.principal_id
    if method == "POST" and path == "/v1/copilot/sessions":
        if set(body) - {"title", "project_id"}:
            raise ValidationError("unsupported Copilot session fields")
        title = body.get("title")
        project_id = body.get("project_id")
        if not isinstance(title, str):
            raise ValidationError("title must be a string")
        if project_id is not None:
            project_id = _require_project_id(project_id)
            access.require_project_exists(project_id=project_id)
            access.require_access(project_id=project_id, principal_id=principal_id)
        return sessions.create_session(
            principal_id=principal_id, title=title, project_id=project_id
        ), "201 Created"
    if method == "GET" and path == "/v1/copilot/sessions":
        values = query.get("project_id")
        project_id = values[0] if values else None
        if project_id is not None:
            access.require_project_exists(project_id=project_id)
            access.require_access(project_id=project_id, principal_id=principal_id)
        return sessions.list_sessions(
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
            session = sessions.get_session(
                session_id=session_id, principal_id=principal_id
            )
            if session.project_id is not None:
                access.require_access(
                    project_id=session.project_id, principal_id=principal_id
                )
            return sessions.respond(
                session_id=session_id, principal_id=principal_id,
                user_message=message,
            ), "200 OK"
        if method == "POST" and action == "archive":
            if body:
                raise ValidationError("archive request body must be empty")
            return sessions.archive_session(
                session_id=session_id, principal_id=principal_id,
            ), "200 OK"
    return {"error": "not_found"}, "404 Not Found"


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


def _route(service: SCCService, director: ProjectDirectorStore, method: str, path: str,
           query: dict[str, list[str]], body: dict[str, Any],
           *, principal: AuthenticatedPrincipal | None = None,
           motor_registry: MotorRegistry | None = None,
           execution_authorization_ref_resolver: Callable[[dict[str, Any]], str | None] | None = None):

    if method == "GET" and path == "/health":
        return {"status": "ok", "service": "scc"}, "200 OK"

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


    if method == "POST" and path.startswith("/v1/projects/") and path.endswith("/baselines"):
        if not isinstance(principal, AuthenticatedPrincipal):
            raise AuthorizationError("trusted project editor principal is required")
        parts = path.strip("/").split("/")
        if len(parts) != 4:
            raise ValidationError("invalid project baseline route")
        content = body.get("content")
        if not isinstance(content, dict):
            raise ValidationError("baseline content must be a JSON object")
        baseline = director.create_baseline_revision(
            project_id=parts[2], content=content,
            created_by=principal.principal_id,
        )
        return baseline, "201 Created"

    if method == "POST" and path.startswith("/v1/project-baselines/") and path.endswith("/approve"):
        if not isinstance(principal, AuthenticatedPrincipal):
            raise AuthorizationError("trusted project administrator principal is required")
        parts = path.strip("/").split("/")
        if len(parts) != 4 or body:
            raise ValidationError("invalid project baseline approval request")
        project_id = director.get_baseline_project_id(parts[2])
        return director.approve_baseline_revision(
            project_id=project_id, baseline_id=parts[2],
            approved_by=principal.principal_id,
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
        if len(parts) == 3:
            return director.get_plan_revision(parts[2]), "200 OK"

    if method == "POST" and path.startswith("/v1/plan-revisions/") and path.endswith("/publish"):
        parts = path.strip("/").split("/")
        if len(parts) == 4 and parts[1] == "plan-revisions" and parts[3] == "publish":
            return director.publish_plan_revision(parts[2]), "200 OK"

    if method == "GET" and path.startswith("/v1/projects/"):
        parts = path.strip("/").split("/")
        if len(parts) == 4 and parts[3] == "contradictions":
            from .project_memory_contradiction_review import ProjectMemoryContradictionReviewQueue
            queue = ProjectMemoryContradictionReviewQueue(service.store.database)
            status_filter = query.get("status", [None])[0]
            total = queue.count_cases(project_id=parts[2], status=status_filter)
            limit = _int_query(query, "limit", 50)
            offset = _int_query(query, "offset", 0)
            items = queue.list_cases(
                project_id=parts[2], status=status_filter,
                limit=limit, offset=offset,
            )
            return {
                "project_id": parts[2],
                "items": items,
                "pagination": {
                    "limit": limit,
                    "offset": offset,
                    "total": total,
                    "has_more": offset + len(items) < total,
                },
            }, "200 OK"
        if (len(parts) == 6 and parts[3] == "contradictions"
                and parts[5] == "dossier"):
            from .project_memory_contradiction_dossier import ProjectMemoryContradictionDossier
            dossier = ProjectMemoryContradictionDossier(service.store.database).get_dossier(
                project_id=parts[2], case_id=parts[4]
            )
            return dossier, "200 OK"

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
        if not isinstance(motor_registry, MotorRegistry):
            raise RuntimeUnavailableError("SCC workload-to-motor registry is not configured")
        motor_binding = motor_registry.assert_principal_binding(principal)
        motor_registry.require_active_motor(motor_binding.motor_id)
        required = ("project_id", "plan_id", "task_id", "action", "idempotency_key", "snapshot_id")
        missing = [key for key in required if not body.get(key)]
        if missing:
            raise ValidationError(f"Missing required fields: {', '.join(missing)}")
        payload = body.get("payload", {})
        if not isinstance(payload, dict):
            raise ValidationError("payload must be a JSON object")
        if "project_context_snapshot" in payload or "snapshot_request" in body:
            raise ValidationError("dispatch accepts only a previously persisted snapshot_id")
        if body["action"] != "opportunity.evaluate":
            raise ValidationError("Snapshot v1 supports opportunity.evaluate only")
        snapshot = ProjectContextSnapshotStore(service.store.database).get(
            snapshot_id=body["snapshot_id"], project_id=body["project_id"],
            principal_id=principal.principal_id,
        )
        request = snapshot["request"]
        if (
            snapshot["project"]["plan_id"] != body["plan_id"]
            or request["task_id"] != body["task_id"]
            or request["principal_id"] != principal.principal_id
            or request["action"] != body["action"]
            or request["idempotency_key"] != body["idempotency_key"]
        ):
            raise AuthorizationError("dispatch request does not match the persisted Snapshot")
        from datetime import datetime, timezone
        expiry = datetime.fromisoformat(snapshot["expires_at"].replace("Z", "+00:00"))
        if expiry <= datetime.now(timezone.utc):
            raise AuthorizationError("Project Context Snapshot has expired")
        context = {
            "snapshot_id": snapshot["snapshot_id"],
            "snapshot_digest": snapshot["snapshot_digest"],
            "contract_version": snapshot["contract_version"],
            "baseline_approval_ref": request["baseline_approval_ref"],
            "context_items": snapshot["context_items"],
        }
        request_digest = opportunity_request_digest(
            project_id=body["project_id"], plan_id=body["plan_id"],
            scc_task_id=body["task_id"], request_id=request["request_id"],
            idea=snapshot["goal"]["idea"], context=context,
        )
        coordinator = getattr(service, "governed_dispatch", None)
        governance = getattr(coordinator, "governance", None)
        if callable(getattr(governance, "find_authorization", None)):
            authorization = governance.find_authorization(
                project_id=body["project_id"], plan_id=body["plan_id"],
                task_id=body["task_id"], principal_id=principal.principal_id,
                request_digest=request_digest,
            )
            authorization_ref = authorization.authorization_id
        else:
            authorization_ref = _resolve_execution_authorization_ref(
                execution_authorization_ref_resolver,
                {
                    "project_id": body["project_id"], "plan_id": body["plan_id"],
                    "task_id": body["task_id"], "principal_id": principal.principal_id,
                    "action": body["action"], "request_id": request["request_id"],
                    "idempotency_key": body["idempotency_key"],
                    "snapshot_id": snapshot["snapshot_id"],
                    "snapshot_digest": snapshot["snapshot_digest"],
                    "baseline_approval_ref": request["baseline_approval_ref"],
                    "context": context, "expires_at": snapshot["expires_at"],
                },
            )
        if not callable(getattr(governance, "get_authorization", None)):
            raise RuntimeUnavailableError("SCC durable authorization lookup is unavailable")
        authorization = governance.get_authorization(authorization_ref)
        if (
            authorization.project_id != body["project_id"]
            or authorization.plan_id != body["plan_id"]
            or authorization.task_id != body["task_id"]
            or authorization.principal_id != principal.principal_id
            or authorization.decision != "ALLOW"
            or authorization.revoked_at is not None
            or authorization.request_digest != request_digest
        ):
            raise AuthorizationError("Persisted authorization does not match the approved Snapshot")
        bound_fields = {
            "project_id": body["project_id"], "scc_task_id": body["task_id"],
            "plan_id": body["plan_id"], "request_id": request["request_id"],
            "authorization_ref": authorization_ref,
            "authorization_id": authorization.authorization_id,
            "approved_by": authorization.approved_by,
            "execution_principal": authorization.principal_id,
            "baseline_approval_ref": request["baseline_approval_ref"],
            "idea": snapshot["goal"]["idea"], "context": context,
            "idempotency_key": body["idempotency_key"],
        }
        for field, expected in bound_fields.items():
            if field in payload and payload[field] != expected:
                raise ValidationError(f"payload {field} does not match the persisted Snapshot")
        payload.update(bound_fields)
        payload["project_context_snapshot"] = snapshot
        operation = service.dispatch(
            project_id=body["project_id"], plan_id=body["plan_id"],
            task_id=body["task_id"], principal_id=principal.principal_id,
            action=body["action"], payload=payload,
            idempotency_key=body["idempotency_key"],
            authorization_id=authorization.authorization_id,
            authorization_request_digest=request_digest,
            motor_id=motor_binding.motor_id,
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
