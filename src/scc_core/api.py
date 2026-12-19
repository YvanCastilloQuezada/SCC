"""Minimal authenticated WSGI API for SCC's canonical project/task/operation surface.

This module uses only the Python standard library. It deliberately exposes SCC,
not Cayu's API. Production deployment still requires TLS termination, secret
management, network restrictions, and a real identity/authorization provider.
"""

from __future__ import annotations

import hmac
import json
import os
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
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
            if path.startswith("/v1/copilot/"):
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
            elif _requires_execution_principal(method, path):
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


def _requires_execution_principal(method: str, path: str) -> bool:
    """Endpoints that mutate dispatch intent or dispatch operations require a
    verified principal with execution:dispatch. Read-only verification endpoints
    (GET authorizations / GET dispatch intents) remain service-bearer only."""
    if method == "POST" and path == "/v1/operations/dispatch":
        return True
    parts = path.strip("/").split("/")
    if (
        method == "POST"
        and len(parts) == 4
        and parts[0:2] == ["v1", "execution-dispatch-intents"]
        and parts[3] in {
            "dispatch",
            "claim",
            "claim-submission-recovery",
            "submission-started",
            "runtime-submission",
        }
    ):
        return True
    return False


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


    # --- ENDPOINTS FORMALES PARA ARKI COCKPIT ---
    if method == "POST" and path == "/v1/execution-authorizations":
        if not isinstance(principal, AuthenticatedPrincipal):
            raise AuthorizationError("trusted execution principal is required")
        required = ("project_id", "plan_id", "task_id", "decision", "policy_version", "limits", "expires_at", "request_digest")
        missing = [k for k in required if k not in body]
        if missing: raise ValidationError(f"Missing fields: {missing}")
        auth = governance.authorize(
            project_id=body["project_id"], plan_id=body["plan_id"], task_id=body["task_id"],
            principal_id=principal.principal_id, decision=body["decision"],
            policy_version=body["policy_version"], limits=body["limits"],
            expires_at=body["expires_at"], request_digest=body["request_digest"]
        )
        return asdict(auth), "201 Created"

    if method == "POST" and path == "/v1/execution-dispatch-intents":
        if not isinstance(principal, AuthenticatedPrincipal):
            raise AuthorizationError("trusted execution principal is required")
        required = ("authorization_id", "idempotency_key", "request_digest")
        missing = [k for k in required if k not in body]
        if missing: raise ValidationError(f"Missing fields: {missing}")
        intent, created = governance.create_intent(
            body["authorization_id"], idempotency_key=body["idempotency_key"],
            request_digest=body["request_digest"]
        )
        return asdict(intent), "201 Created"

    if method == "POST" and path == "/v1/budget-reservations":
        if not isinstance(principal, AuthenticatedPrincipal):
            raise AuthorizationError("trusted execution principal is required")
        required = ("intent_id", "reserved_tokens")
        missing = [k for k in required if k not in body]
        if missing: raise ValidationError(f"Missing fields: {missing}")
        from scc_core.budget_ledger import BudgetLedger
        budget = BudgetLedger(service.store.database)
        reservation, created = budget.reserve(body["intent_id"], reserved_tokens=body["reserved_tokens"])
        return asdict(reservation), "201 Created"

    return {"error": "not_found"}, "404 Not Found"


def _submit_to_cayu(payload: dict[str, Any]) -> dict[str, Any]:
    """Call the trusted CAYU dispatch adapter; SCC remains the only authority."""
    endpoint = os.environ.get("CAYU_SCC_DISPATCH_URL", "").strip()
    token = os.environ.get("CAYU_SCC_DISPATCH_TOKEN", "").strip()
    if not endpoint or not token:
        raise RuntimeUnavailableError("CAYU dispatch adapter is not configured")
    parsed = urlsplit(endpoint)
    loopback = parsed.hostname in {"localhost", "127.0.0.1", "::1"}
    allow_http = (
        os.environ.get("CAYU_SCC_DISPATCH_ALLOW_HTTP_INTERNAL", "").strip().lower()
        == "true"
    )
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValidationError("CAYU dispatch URL must be an absolute HTTP(S) URL")
    if parsed.scheme == "http" and not (loopback or allow_http):
        raise ValidationError("Remote CAYU dispatch requires HTTPS or explicit internal HTTP opt-in")
    try:
        timeout = float(os.environ.get("CAYU_SCC_DISPATCH_TIMEOUT_SECONDS", "10"))
    except ValueError:
        raise ValidationError("CAYU dispatch timeout must be numeric") from None
    if timeout <= 0:
        raise ValidationError("CAYU dispatch timeout must be positive")
    request = Request(
        endpoint,
        data=json.dumps(
            payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False
        ).encode("utf-8"),
        headers={
            "Accept": "application/json",
            "Content-Type": "application/json",
            "Authorization": f"Bearer {token}",
        },
        method="POST",
    )
    try:
        with urlopen(request, timeout=timeout) as response:
            status = getattr(response, "status", 200)
            raw = response.read()
    except HTTPError as exc:
        if exc.code == 409:
            raise ConflictError("CAYU rejected the dispatch due to an intent conflict") from None
        raise RuntimeUnavailableError(
            f"CAYU dispatch adapter returned HTTP {exc.code}"
        ) from None
    except (URLError, TimeoutError, OSError):
        raise RuntimeUnavailableError(
            "CAYU dispatch adapter is unavailable; intent must be reconciled"
        ) from None
    if status < 200 or status >= 300:
        raise RuntimeUnavailableError(f"CAYU dispatch adapter returned HTTP {status}")
    try:
        result = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise RuntimeUnavailableError("CAYU dispatch adapter returned invalid JSON") from None
    if not isinstance(result, dict):
        raise RuntimeUnavailableError("CAYU dispatch adapter response must be an object")
    return result


def _route(service: SCCService, director: ProjectDirectorStore, method: str, path: str,
           query: dict[str, list[str]], body: dict[str, Any],
           *, principal: AuthenticatedPrincipal | None = None):
    if method == "GET" and path.startswith("/v1/execution-authorizations/"):
        parts = path.strip("/").split("/")
        if len(parts) == 3 and parts[2]:
            from .execution_governance import ExecutionGovernanceStore
            governance = ExecutionGovernanceStore(service.store.database)
            authorization = governance.get_authorization(parts[2])
            # Return only the execution-verification projection. The principal
            # identity and free-text revocation reason are not needed by CAYU.
            return {
                "authorization_id": authorization.authorization_id,
                "project_id": authorization.project_id,
                "plan_id": authorization.plan_id,
                "task_id": authorization.task_id,
                "decision": authorization.decision,
                "policy_version": authorization.policy_version,
                "limits": authorization.limits,
                "request_digest": authorization.request_digest,
                "decided_at": authorization.decided_at,
                "expires_at": authorization.expires_at,
                "revoked_at": authorization.revoked_at,
            }, "200 OK"

    if method == "GET" and path == "/health":
        return {"status": "ok", "service": "scc"}, "200 OK"

    if method == "GET" and path.startswith("/v1/execution-dispatch-intents/"):
        parts = path.strip("/").split("/")
        if len(parts) == 3 and parts[2]:
            from .execution_governance import ExecutionGovernanceStore
            governance = ExecutionGovernanceStore(service.store.database)
            intent = governance.get_intent(parts[2])
            return {
                "intent_id": intent.intent_id,
                "authorization_id": intent.authorization_id,
                "project_id": intent.project_id,
                "plan_id": intent.plan_id,
                "task_id": intent.task_id,
                "idempotency_key": intent.idempotency_key,
                "request_digest": intent.request_digest,
                "state": intent.state,
                "fencing_token": intent.fencing_token,
                "attempt_number": intent.attempt_number,
                "runtime_name": intent.runtime_name,
                "runtime_execution_id": intent.runtime_execution_id,
                "updated_at": intent.updated_at,
            }, "200 OK"

    if method == "POST" and path.startswith("/v1/execution-dispatch-intents/") and path.endswith("/dispatch"):
        parts = path.strip("/").split("/")
        if len(parts) == 4 and parts[0:2] == ["v1", "execution-dispatch-intents"]:
            intent_id = parts[2]
            if not intent_id:
                raise ValidationError("intent_id is required")
            allowed = {
                "project_id", "plan_id", "scc_task_id", "request_id",
                "authorization_ref", "request_digest", "idea", "context",
            }
            if set(body) != allowed:
                raise ValidationError("dispatch payload has missing or unsupported fields")
            payload = dict(body)
            payload["dispatch_intent_ref"] = intent_id
            result = _submit_to_cayu(payload)
            if result.get("dispatch_intent_ref") != intent_id:
                raise RuntimeUnavailableError("CAYU returned a mismatched dispatch intent")
            if not isinstance(result.get("task_id"), str) or not result["task_id"].strip():
                raise RuntimeUnavailableError("CAYU returned no runtime task identity")
            if result.get("status") != "SUBMITTED":
                raise RuntimeUnavailableError("CAYU did not confirm task submission")
            return result, "202 Accepted"

    if path.startswith("/v1/execution-dispatch-intents/"):
        parts = path.strip("/").split("/")
        if len(parts) == 4 and parts[0:2] == ["v1", "execution-dispatch-intents"]:
            from .execution_governance import ExecutionGovernanceStore
            governance = ExecutionGovernanceStore(service.store.database)
            intent_id, action = parts[2], parts[3]
            if not intent_id:
                raise ValidationError("intent_id is required")
            if method == "POST" and action == "claim":
                if set(body) != {"worker_id", "lease_seconds"}:
                    raise ValidationError("claim requires worker_id and lease_seconds only")
                intent = governance.claim_intent(
                    intent_id,
                    worker_id=body["worker_id"],
                    lease_seconds=body["lease_seconds"],
                )
            elif method == "POST" and action == "claim-submission-recovery":
                if set(body) != {"worker_id", "lease_seconds"}:
                    raise ValidationError(
                        "claim-submission-recovery requires worker_id and lease_seconds only"
                    )
                intent = governance.claim_submission_recovery(
                    intent_id,
                    worker_id=body["worker_id"],
                    lease_seconds=body["lease_seconds"],
                )
            elif method == "POST" and action == "submission-started":
                if set(body) != {"worker_id", "fencing_token"}:
                    raise ValidationError(
                        "submission-started requires worker_id and fencing_token only"
                    )
                intent = governance.mark_submission_started(
                    intent_id,
                    worker_id=body["worker_id"],
                    fencing_token=body["fencing_token"],
                )
            elif method == "POST" and action == "runtime-submission":
                if set(body) != {"worker_id", "fencing_token", "runtime_name", "runtime_execution_id", "status"}:
                    raise ValidationError(
                        "runtime-submission requires worker_id, fencing_token, runtime_name, runtime_execution_id and status only"
                    )
                intent = governance.record_runtime_submission(
                    intent_id,
                    worker_id=body["worker_id"],
                    fencing_token=body["fencing_token"],
                    runtime_name=body["runtime_name"],
                    runtime_execution_id=body["runtime_execution_id"],
                    status=body["status"],
                )
            else:
                intent = None
            if intent is not None:
                return {
                    "intent_id": intent.intent_id,
                    "authorization_id": intent.authorization_id,
                    "project_id": intent.project_id,
                    "plan_id": intent.plan_id,
                    "task_id": intent.task_id,
                    "idempotency_key": intent.idempotency_key,
                    "request_digest": intent.request_digest,
                    "state": intent.state,
                    "claim_owner": intent.claim_owner,
                    "claim_expires_at": intent.claim_expires_at,
                    "fencing_token": intent.fencing_token,
                    "attempt_number": intent.attempt_number,
                    "runtime_name": intent.runtime_name,
                    "runtime_execution_id": intent.runtime_execution_id,
                    "updated_at": intent.updated_at,
                }, "200 OK"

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
        required = ("project_id", "task_id", "action", "idempotency_key")
        missing = [key for key in required if not body.get(key)]
        if missing:
            raise ValidationError(f"Missing required fields: {', '.join(missing)}")
        payload = body.get("payload", {})
        if not isinstance(payload, dict):
            raise ValidationError("payload must be a JSON object")
        operation = service.dispatch(
            project_id=body["project_id"],
            task_id=body["task_id"],
            principal_id=principal.principal_id,
            action=body["action"],
            payload=payload,
            idempotency_key=body["idempotency_key"],
        )
        return operation, "202 Accepted"


    # --- ENDPOINTS FORMALES PARA ARKI COCKPIT ---
    if method == "POST" and path == "/v1/execution-authorizations":
        if not isinstance(principal, AuthenticatedPrincipal):
            raise AuthorizationError("trusted execution principal is required")
        required = ("project_id", "plan_id", "task_id", "decision", "policy_version", "limits", "expires_at", "request_digest")
        missing = [k for k in required if k not in body]
        if missing: raise ValidationError(f"Missing fields: {missing}")
        auth = governance.authorize(
            project_id=body["project_id"], plan_id=body["plan_id"], task_id=body["task_id"],
            principal_id=principal.principal_id, decision=body["decision"],
            policy_version=body["policy_version"], limits=body["limits"],
            expires_at=body["expires_at"], request_digest=body["request_digest"]
        )
        return asdict(auth), "201 Created"

    if method == "POST" and path == "/v1/execution-dispatch-intents":
        if not isinstance(principal, AuthenticatedPrincipal):
            raise AuthorizationError("trusted execution principal is required")
        required = ("authorization_id", "idempotency_key", "request_digest")
        missing = [k for k in required if k not in body]
        if missing: raise ValidationError(f"Missing fields: {missing}")
        intent, created = governance.create_intent(
            body["authorization_id"], idempotency_key=body["idempotency_key"],
            request_digest=body["request_digest"]
        )
        return asdict(intent), "201 Created"

    if method == "POST" and path == "/v1/budget-reservations":
        if not isinstance(principal, AuthenticatedPrincipal):
            raise AuthorizationError("trusted execution principal is required")
        required = ("intent_id", "reserved_tokens")
        missing = [k for k in required if k not in body]
        if missing: raise ValidationError(f"Missing fields: {missing}")
        from scc_core.budget_ledger import BudgetLedger
        budget = BudgetLedger(service.store.database)
        reservation, created = budget.reserve(body["intent_id"], reserved_tokens=body["reserved_tokens"])
        return asdict(reservation), "201 Created"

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
