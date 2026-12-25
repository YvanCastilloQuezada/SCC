"""Minimal authenticated WSGI API for SCC's canonical project/task/operation surface.

This module uses only the Python standard library. It deliberately exposes SCC,
not Cayu's API. Production deployment still requires TLS termination, secret
management, network restrictions, and a real identity/authorization provider.
"""

from __future__ import annotations

import hmac
import json
import os
from dataclasses import asdict, is_dataclass
from enum import Enum
from datetime import datetime, timezone
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
from urllib.parse import parse_qs

from .errors import (
    AuthorizationError, ConflictError, InvalidTransitionError, NotFoundError,
    RuntimeUnavailableError, ValidationError,
)
from .identity import AuthenticatedPrincipal
from .motor_registry import MotorRegistry
from .models import OperationStatus, TaskStatus
from .planning import PlannedTask
from .project_director import ProjectDirectorStore
from .service import SCCService

_MAX_BODY_BYTES = 1_048_576
_COPILOT_USE_PERMISSION = "copilot:use"
_EXECUTION_DISPATCH_PERMISSION = "execution:dispatch"
_EXECUTION_RECONCILE_PERMISSION = "execution:reconcile"
_EXECUTION_WORKER_PERMISSION = "execution:worker"
_MOTOR_ADMIN_PERMISSION = "execution:motors:admin"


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
    motor_registry = MotorRegistry(service.store.database)
    if principal_resolver is not None and not callable(principal_resolver):
        raise ValidationError("principal_resolver must be callable")
    effective_principal_resolver = principal_resolver
    if effective_principal_resolver is None:
        from .workload_auth import WorkloadTokenVerifier
        workload_verifier = WorkloadTokenVerifier.from_environment(service.store.database)
        if workload_verifier is not None:
            effective_principal_resolver = workload_verifier.resolve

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
            if path == "/v1/budget/attribution" and method == "GET":
                if effective_principal_resolver is None:
                    raise AuthorizationError("trusted budget reader resolver is required")
                principal = effective_principal_resolver(environ)
                if not isinstance(principal, AuthenticatedPrincipal):
                    raise AuthorizationError("verified budget reader is missing")
                if "execution:budget:read" not in principal.permissions:
                    raise AuthorizationError("principal lacks budget read permission")
                from .budget_ledger import BudgetLedger
                project_id = query.get("project_id", [None])[0]
                result = {
                    "project_id": project_id,
                    "groups": BudgetLedger(service.store.database).usage_attribution(
                        project_id=project_id
                    ),
                    "attribution_dimensions": [
                        "project_id", "principal_id", "motor_id", "reservation_state"
                    ],
                    "provider_model_attribution": "unavailable_without_verified_provider_receipt",
                }
                status = "200 OK"
            elif path == "/v1/federated-peers" or path.startswith("/v1/federated-peers/") or path == "/v1/federation/authorize":
                if effective_principal_resolver is None:
                    raise AuthorizationError("trusted federation principal resolver is required")
                principal = effective_principal_resolver(environ)
                if not isinstance(principal, AuthenticatedPrincipal):
                    raise AuthorizationError("verified federation principal is missing")
                from .federation_registry import FederatedPeerRegistry
                federation = FederatedPeerRegistry(service.store.database)
                if path == "/v1/federated-peers" and method == "POST":
                    if "federation:admin" not in principal.permissions:
                        raise AuthorizationError("principal lacks federation administration permission")
                    required = {"issuer", "subject", "endpoint", "credential_key_id",
                                "credential_fingerprint", "project_ids", "capabilities"}
                    if set(body) != required:
                        raise ValidationError("federated peer registration fields are incomplete or unsupported")
                    peer, created = federation.register_peer(**body)
                    result = {
                        "peer_id": peer.peer_id, "issuer": peer.issuer,
                        "subject": peer.subject, "endpoint": peer.endpoint,
                        "project_ids": peer.project_ids, "capabilities": peer.capabilities,
                        "status": peer.status, "created": created,
                    }
                    status = "201 Created" if created else "200 OK"
                elif path == "/v1/federated-peers" and method == "GET":
                    if "federation:admin" not in principal.permissions:
                        raise AuthorizationError("principal lacks federation administration permission")
                    status_filter = query.get("status", [None])[0]
                    result = [{
                        "peer_id": peer.peer_id, "issuer": peer.issuer,
                        "subject": peer.subject, "endpoint": peer.endpoint,
                        "project_ids": peer.project_ids, "capabilities": peer.capabilities,
                        "status": peer.status, "registered_at": peer.registered_at,
                        "updated_at": peer.updated_at,
                    } for peer in federation.list_peers(status=status_filter)]
                    status = "200 OK"
                elif path.startswith("/v1/federated-peers/") and path.endswith("/status") and method == "POST":
                    if "federation:admin" not in principal.permissions:
                        raise AuthorizationError("principal lacks federation administration permission")
                    parts = path.strip("/").split("/")
                    if len(parts) != 4 or set(body) != {"status", "reason"}:
                        raise ValidationError("peer status update requires status and reason")
                    peer = federation.set_status(peer_id=parts[2], **body)
                    result = {"peer_id": peer.peer_id, "status": peer.status,
                              "updated_at": peer.updated_at}
                    status = "200 OK"
                elif path == "/v1/federation/authorize" and method == "GET":
                    if "federation:access" not in principal.permissions:
                        raise AuthorizationError("principal lacks federated access permission")
                    if not principal.credential_key_id or not principal.credential_fingerprint:
                        raise AuthorizationError("verified credential binding is unavailable")
                    project_id = query.get("project_id", [None])[0]
                    capability = query.get("capability", [None])[0]
                    peer = federation.authorize(
                        issuer=principal.issuer, subject=principal.principal_id,
                        credential_key_id=principal.credential_key_id,
                        credential_fingerprint=principal.credential_fingerprint,
                        project_id=project_id, capability=capability,
                    )
                    result = {"authorized": True, "peer_id": peer.peer_id,
                              "project_id": project_id, "capability": capability}
                    status = "200 OK"
                else:
                    result, status = {"error": "not_found"}, "404 Not Found"
            elif path.startswith("/v1/copilot/"):
                if copilot_sessions is None:
                    raise RuntimeUnavailableError("Copilot session service is not configured")
                if effective_principal_resolver is None:
                    raise AuthorizationError("trusted principal resolver is not configured")
                principal = effective_principal_resolver(environ)
                if not isinstance(principal, AuthenticatedPrincipal):
                    raise AuthorizationError("verified principal is missing")
                if _COPILOT_USE_PERMISSION not in principal.permissions:
                    raise AuthorizationError("principal lacks Copilot permission")
                result, status = _copilot_route(
                    copilot_sessions, principal.principal_id, method, path, query, body
                )
            elif method == "POST" and path.startswith("/v1/motor-dispatch-permits/") and path.endswith("/consume"):
                if effective_principal_resolver is None:
                    raise AuthorizationError("trusted worker principal resolver is required to consume a dispatch permit")
                principal = effective_principal_resolver(environ)
                if not isinstance(principal, AuthenticatedPrincipal):
                    raise AuthorizationError("verified worker principal is missing")
                if _EXECUTION_WORKER_PERMISSION not in principal.permissions:
                    raise AuthorizationError("principal lacks execution worker permission")
                motor_registry.assert_principal_binding(principal)
                result, status = _route(
                    service, director, method, path, query, body,
                    principal=principal, motor_registry=motor_registry
                )
            elif method == "POST" and (
                path == "/v1/motors"
                or path == "/v1/motor-bindings"
                or path == "/v1/motor-bindings/revoke"
                or (path.startswith("/v1/motors/") and path.endswith("/status"))
            ):
                if effective_principal_resolver is None:
                    raise AuthorizationError("trusted SCC motor administrator resolver is required")
                principal = effective_principal_resolver(environ)
                if not isinstance(principal, AuthenticatedPrincipal):
                    raise AuthorizationError("verified SCC motor administrator is missing")
                if _MOTOR_ADMIN_PERMISSION not in principal.permissions:
                    raise AuthorizationError("principal lacks SCC motor administration permission")
                result, status = _route(
                    service, director, method, path, query, body,
                    principal=principal, motor_registry=motor_registry
                )
            elif (
                method == "POST"
                and path.startswith("/v1/execution-dispatch-intents/")
                and path.endswith((
                    "/claim", "/claim-submission-recovery",
                    "/submission-started", "/runtime-submission",
                ))
            ):
                if effective_principal_resolver is None:
                    raise AuthorizationError(
                        "trusted worker principal resolver is required for lifecycle mutation"
                    )
                principal = effective_principal_resolver(environ)
                if not isinstance(principal, AuthenticatedPrincipal):
                    raise AuthorizationError("verified worker principal is missing")
                if _EXECUTION_WORKER_PERMISSION not in principal.permissions:
                    raise AuthorizationError("principal lacks execution worker permission")
                motor_registry.assert_principal_binding(principal)
                result, status = _route(
                    service, director, method, path, query, body,
                    principal=principal, motor_registry=motor_registry
                )
            elif (
                method == "POST"
                and (
                    path == "/v1/operations/dispatch"
                    or (
                        path.startswith("/v1/execution-dispatch-intents/")
                        and path.endswith(("/dispatch", "/reconcile"))
                    )
                )
            ):
                if effective_principal_resolver is None:
                    raise AuthorizationError("trusted principal resolver is required for execution")
                principal = effective_principal_resolver(environ)
                if not isinstance(principal, AuthenticatedPrincipal):
                    raise AuthorizationError("verified execution principal is missing")
                required_permission = (
                    _EXECUTION_RECONCILE_PERMISSION if path.endswith("/reconcile")
                    else _EXECUTION_DISPATCH_PERMISSION
                )
                if required_permission not in principal.permissions:
                    raise AuthorizationError("principal lacks required execution permission")
                result, status = _route(
                    service, director, method, path, query, body,
                    principal=principal, motor_registry=motor_registry
                )
            else:
                result, status = _route(
                    service, director, method, path, query, body,
                    motor_registry=motor_registry
                )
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


def _submit_to_cayu(payload: dict[str, Any]) -> dict[str, Any]:
    """Submit one already-authorized SCC dispatch intent to the trusted CAYU route."""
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
        raise ValidationError(
            "Remote CAYU dispatch requires HTTPS or explicit internal HTTP opt-in"
        )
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
            raise ConflictError("CAYU rejected dispatch due to an intent conflict") from None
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
           *, principal: AuthenticatedPrincipal | None = None,
           motor_registry: MotorRegistry | None = None):
    if method == "POST" and path.startswith("/v1/motor-dispatch-permits/") and path.endswith("/consume"):
        if not isinstance(principal, AuthenticatedPrincipal) or motor_registry is None:
            raise AuthorizationError("verified worker and SCC motor registry are required")
        parts = path.strip("/").split("/")
        if len(parts) != 4 or set(body) != {"intent_id", "motor_id", "request_digest"}:
            raise ValidationError("permit consumption requires intent_id, motor_id and request_digest")
        binding = motor_registry.assert_principal_binding(principal)
        if body["motor_id"] != binding.motor_id:
            raise AuthorizationError("worker cannot consume a permit for another motor")
        permit = motor_registry.consume_dispatch_permit(
            parts[2], body["intent_id"], body["motor_id"], body["request_digest"]
        )
        return {
            "permit_id": permit["permit_id"],
            "intent_id": permit["intent_id"],
            "motor_id": permit["motor_id"],
            "request_digest": permit["request_digest"],
            "lifecycle_generation": permit["lifecycle_generation"],
            "status": permit["status"],
            "consumed_at": permit["consumed_at"],
        }, "200 OK"

    if method == "POST" and path == "/v1/motors":
        if not isinstance(principal, AuthenticatedPrincipal) or _MOTOR_ADMIN_PERMISSION not in principal.permissions:
            raise AuthorizationError("SCC motor administrator is required")
        if motor_registry is None or set(body) != {"motor_id", "motor_type"}:
            raise ValidationError("motor registration requires motor_id and motor_type")
        actor = f"{principal.issuer}:{principal.principal_id}"
        motor = motor_registry.register_motor(
            body["motor_id"], body["motor_type"], created_by=actor
        )
        return motor, "201 Created"

    if method == "POST" and path == "/v1/motor-bindings":
        if not isinstance(principal, AuthenticatedPrincipal) or _MOTOR_ADMIN_PERMISSION not in principal.permissions:
            raise AuthorizationError("SCC motor administrator is required")
        if motor_registry is None or set(body) != {"issuer", "principal_id", "motor_id"}:
            raise ValidationError("motor binding requires issuer, principal_id and motor_id")
        actor = f"{principal.issuer}:{principal.principal_id}"
        binding = motor_registry.bind_principal(
            body["issuer"], body["principal_id"], body["motor_id"], created_by=actor
        )
        return binding, "201 Created"

    if method == "POST" and path == "/v1/motor-bindings/revoke":
        if not isinstance(principal, AuthenticatedPrincipal) or _MOTOR_ADMIN_PERMISSION not in principal.permissions:
            raise AuthorizationError("SCC motor administrator is required")
        if motor_registry is None or set(body) != {"issuer", "principal_id", "reason"}:
            raise ValidationError("binding revocation requires issuer, principal_id and reason")
        actor = f"{principal.issuer}:{principal.principal_id}"
        binding = motor_registry.revoke_binding(
            body["issuer"], body["principal_id"], revoked_by=actor, reason=body["reason"]
        )
        return binding, "200 OK"

    if method == "POST" and path.startswith("/v1/motors/") and path.endswith("/status"):
        if not isinstance(principal, AuthenticatedPrincipal) or _MOTOR_ADMIN_PERMISSION not in principal.permissions:
            raise AuthorizationError("SCC motor administrator is required")
        parts = path.strip("/").split("/")
        if motor_registry is None or len(parts) != 4 or set(body) != {"status", "reason"}:
            raise ValidationError("motor status change requires motor_id, status and reason")
        actor = f"{principal.issuer}:{principal.principal_id}"
        motor = motor_registry.set_motor_status(
            parts[2], body["status"], changed_by=actor, reason=body["reason"]
        )
        return motor, "200 OK"

    if method == "POST" and path.startswith("/v1/execution-dispatch-intents/") and path.endswith("/dispatch"):
        if not isinstance(principal, AuthenticatedPrincipal):
            raise AuthorizationError("trusted execution principal is required")
        if _EXECUTION_DISPATCH_PERMISSION not in principal.permissions:
            raise AuthorizationError("principal lacks execution dispatch permission")
        parts = path.strip("/").split("/")
        if len(parts) != 4 or parts[0:2] != ["v1", "execution-dispatch-intents"]:
            raise NotFoundError("Dispatch intent not found")
        intent_id = parts[2]
        allowed = {
            "project_id", "plan_id", "scc_task_id", "request_id",
            "authorization_ref", "request_digest", "idea", "context",
        }
        if not intent_id or set(body) != allowed:
            raise ValidationError("dispatch payload has missing or unsupported fields")

        from .execution_governance import ExecutionGovernanceStore, opportunity_request_digest
        governance = ExecutionGovernanceStore(service.store.database)
        intent = governance.get_intent(intent_id)
        authorization = governance.get_authorization(intent.authorization_id)

        if (
            body.get("authorization_ref") != authorization.authorization_id
            or body.get("project_id") != intent.project_id
            or body.get("plan_id") != intent.plan_id
            or body.get("scc_task_id") != intent.task_id
            or body.get("request_digest") != intent.request_digest
            or authorization.motor_id is None
            or authorization.motor_id != intent.motor_id
        ):
            raise AuthorizationError("Dispatch payload does not match the authorized intent")

        if authorization.decision != "ALLOW" or authorization.revoked_at is not None:
            raise AuthorizationError("Execution authorization is not active")
        try:
            expiry = datetime.fromisoformat(
                authorization.expires_at.replace("Z", "+00:00")
            )
        except (AttributeError, TypeError, ValueError):
            raise AuthorizationError("Execution authorization expiry is invalid") from None
        if expiry.tzinfo is None or expiry.astimezone(timezone.utc) <= datetime.now(timezone.utc):
            raise AuthorizationError("Execution authorization has expired")

        try:
            computed_digest = opportunity_request_digest(
                project_id=body["project_id"],
                plan_id=body["plan_id"],
                scc_task_id=body["scc_task_id"],
                request_id=body["request_id"],
                idea=body["idea"],
                context=body.get("context"),
            )
        except (TypeError, ValueError, ValidationError):
            raise ValidationError("Opportunity dispatch payload is invalid") from None
        if computed_digest != intent.request_digest:
            raise AuthorizationError("Opportunity request digest does not match authorization")

        from .budget_ledger import BudgetLedger
        budget = BudgetLedger(service.store.database)
        reserved_tokens = authorization.limits.get("max_tokens")
        reserved_cost = authorization.limits.get("max_cost_microunits")
        if reserved_tokens is None and reserved_cost is None:
            raise AuthorizationError(
                "SCC authorization must include a token or cost ceiling before dispatch"
            )
        budget.reserve(
            intent_id,
            reserved_tokens=reserved_tokens,
            reserved_cost_microunits=reserved_cost,
        )

        if intent.state == "SUBMITTED" and intent.runtime_execution_id:
            return {
                "task_id": intent.runtime_execution_id,
                "dispatch_intent_ref": intent.intent_id,
                "status": "SUBMITTED",
                "recovered": True,
            }, "202 Accepted"
        if intent.state not in {"PREPARED", "CLAIMED", "SUBMISSION_STARTED", "UNKNOWN"}:
            raise ConflictError("Dispatch intent is not in a dispatchable state")

        if not intent.motor_id:
            raise AuthorizationError("Dispatch intent has no SCC motor binding")
        if motor_registry is None:
            raise AuthorizationError("SCC motor registry is unavailable")
        motor_registry.require_active_motor(intent.motor_id)
        # The permit is consumed by the authenticated CAYU workload immediately
        # before native task acceptance; SCC does not hold a DB lock over HTTP.
        permit_id = f"permit_{intent_id}"
        permit = motor_registry.issue_dispatch_permit(
            permit_id, intent_id, intent.motor_id, intent.request_digest,
            expires_at=authorization.expires_at,
            created_by=f"{principal.issuer}:{principal.principal_id}",
        )
        if permit["status"] not in {"ISSUED", "CONSUMED"}:
            raise AuthorizationError("dispatch permit is not active")
        payload = dict(body)
        payload["dispatch_intent_ref"] = intent_id
        payload["motor_id"] = intent.motor_id
        payload["dispatch_permit_id"] = permit_id
        result = _submit_to_cayu(payload)
        if result.get("dispatch_intent_ref") != intent_id:
            raise RuntimeUnavailableError("CAYU returned a mismatched dispatch intent")
        if not isinstance(result.get("task_id"), str) or not result["task_id"].strip():
            raise RuntimeUnavailableError("CAYU returned no runtime task identity")
        if result.get("status") != "SUBMITTED":
            raise RuntimeUnavailableError("CAYU did not confirm task submission")
        return result, "202 Accepted"

    if method == "GET" and path.startswith("/v1/execution-authorizations/"):
        parts = path.strip("/").split("/")
        if len(parts) == 3 and parts[2]:
            from .execution_governance import ExecutionGovernanceStore
            governance = ExecutionGovernanceStore(service.store.database)
            authorization = governance.get_authorization(parts[2])
            # Minimal verification projection; do not expose principal or revocation text.
            return {
                "authorization_id": authorization.authorization_id,
                "project_id": authorization.project_id,
                "plan_id": authorization.plan_id,
                "task_id": authorization.task_id,
                "motor_id": authorization.motor_id,
                "decision": authorization.decision,
                "policy_version": authorization.policy_version,
                "limits": authorization.limits,
                "request_digest": authorization.request_digest,
                "decided_at": authorization.decided_at,
                "expires_at": authorization.expires_at,
                "revoked_at": authorization.revoked_at,
            }, "200 OK"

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
                "motor_id": intent.motor_id,
                "idempotency_key": intent.idempotency_key,
                "request_digest": intent.request_digest,
                "state": intent.state,
                "fencing_token": intent.fencing_token,
                "attempt_number": intent.attempt_number,
                "runtime_name": intent.runtime_name,
                "runtime_execution_id": intent.runtime_execution_id,
                "updated_at": intent.updated_at,
            }, "200 OK"

    if path.startswith("/v1/execution-dispatch-intents/"):
        parts = path.strip("/").split("/")
        if len(parts) == 4 and parts[0:2] == ["v1", "execution-dispatch-intents"]:
            from .execution_governance import ExecutionGovernanceStore
            governance = ExecutionGovernanceStore(service.store.database)
            intent_id, action = parts[2], parts[3]
            if not intent_id:
                raise ValidationError("intent_id is required")
            if method == "POST" and action == "reconcile":
                if not isinstance(principal, AuthenticatedPrincipal):
                    raise AuthorizationError("trusted execution principal is required")
                if set(body):
                    raise ValidationError("reconcile accepts no request body fields")
                from .budget_ledger import BudgetLedger
                from .opportunity_reconciliation import SCCOpportunityReconciliationAdapter
                from .runtime import CayuOpportunityHTTPTransport

                base_url = os.environ.get("CAYU_SCC_READBACK_BASE_URL", "").strip()
                token = os.environ.get("CAYU_SCC_DISPATCH_TOKEN", "").strip()
                if not base_url or not token:
                    raise RuntimeUnavailableError("CAYU opportunity readback is not configured")
                try:
                    timeout = float(os.environ.get("CAYU_SCC_READBACK_TIMEOUT_SECONDS", "15"))
                except ValueError:
                    raise ValidationError("CAYU readback timeout must be numeric") from None
                transport = CayuOpportunityHTTPTransport(
                    base_url=base_url,
                    bearer_token=token,
                    timeout_seconds=timeout,
                    allow_insecure_internal_http=(
                        os.environ.get("CAYU_SCC_READBACK_ALLOW_HTTP_INTERNAL", "").strip().lower()
                        == "true"
                    ),
                )
                adapter = SCCOpportunityReconciliationAdapter(
                    runtime=transport,
                    governance=governance,
                    budget=BudgetLedger(service.store.database),
                    worker_id=f"scc-reconciler:{principal.principal_id}",
                )
                return adapter.reconcile(intent_id), "200 OK"
            if method == "POST" and action in {
                "claim", "claim-submission-recovery",
                "submission-started", "runtime-submission",
            }:
                if not isinstance(principal, AuthenticatedPrincipal):
                    raise AuthorizationError("trusted worker principal is required")
                if _EXECUTION_WORKER_PERMISSION not in principal.permissions:
                    raise AuthorizationError("principal lacks execution worker permission")
                if not principal.motor_id:
                    raise AuthorizationError("verified worker principal has no SCC motor binding")

                # worker_id is retained as a wire-compatibility assertion only.
                # The effective worker identity always comes from trusted middleware.
                worker_id = principal.principal_id
                governance = ExecutionGovernanceStore(service.store.database)
                bound_intent = governance.get_intent(intent_id)
                if not bound_intent.motor_id or bound_intent.motor_id != principal.motor_id:
                    raise AuthorizationError("worker principal is not bound to this dispatch motor")
                if body.get("worker_id") != worker_id:
                    raise AuthorizationError(
                        "worker_id must match the authenticated worker principal"
                    )

                if action in {"claim", "claim-submission-recovery"}:
                    if set(body) != {"worker_id", "lease_seconds"}:
                        raise ValidationError(
                            f"{action} requires worker_id and lease_seconds only"
                        )
                    if action == "claim":
                        intent = governance.claim_intent(
                            intent_id, worker_id=worker_id,
                            lease_seconds=body["lease_seconds"],
                        )
                    else:
                        intent = governance.claim_submission_recovery(
                            intent_id, worker_id=worker_id,
                            lease_seconds=body["lease_seconds"],
                        )
                elif action == "submission-started":
                    if set(body) != {"worker_id", "fencing_token"}:
                        raise ValidationError(
                            "submission-started requires worker_id and fencing_token only"
                        )
                    intent = governance.mark_submission_started(
                        intent_id, worker_id=worker_id,
                        fencing_token=body["fencing_token"],
                    )
                else:
                    required = {
                        "worker_id", "fencing_token", "runtime_name",
                        "runtime_execution_id", "status",
                    }
                    if set(body) != required:
                        raise ValidationError(
                            "runtime-submission requires worker_id, fencing_token, "
                            "runtime_name, runtime_execution_id and status only"
                        )
                    intent = governance.record_runtime_submission(
                        intent_id,
                        worker_id=worker_id,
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
        required = (
            "project_id", "plan_id", "task_id", "action",
            "idempotency_key", "target_motor_id",
        )
        missing = [key for key in required if not body.get(key)]
        if missing:
            raise ValidationError(f"Missing required fields: {', '.join(missing)}")
        payload = body.get("payload", {})
        if not isinstance(payload, dict):
            raise ValidationError("payload must be a JSON object")
        if motor_registry is None:
            raise AuthorizationError("SCC motor registry is unavailable")
        target_motor_id = body["target_motor_id"]
        motor_registry.require_active_motor(target_motor_id)
        operation = service.dispatch(
            project_id=body["project_id"],
            plan_id=body["plan_id"],
            task_id=body["task_id"],
            principal_id=principal.principal_id,
            motor_id=target_motor_id,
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
