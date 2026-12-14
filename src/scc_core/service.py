"""Application service coordinating SCC authority and external execution."""

from __future__ import annotations

from typing import Any, Protocol

from .errors import AuthorizationError
from .models import OperationRequest, OperationStatus, new_id
from .runtime import RuntimeAdapter
from .store import SQLiteStore


class ExecutionAuthorizer(Protocol):
    def authorize(
        self, *, actor_id: str, project_id: str, task_id: str,
        action: str, payload: dict[str, Any]
    ) -> bool: ...


class DenyByDefaultAuthorizer:
    """Safe default: no dispatch until a real policy/approval service is supplied."""

    def authorize(self, **_: Any) -> bool:
        return False


class SCCService:
    def __init__(
        self,
        store: SQLiteStore,
        runtime: RuntimeAdapter,
        authorizer: ExecutionAuthorizer | None = None,
    ) -> None:
        self.store = store
        self.runtime = runtime
        self.authorizer = authorizer or DenyByDefaultAuthorizer()

    def create_project(self, name: str, description: str = ""):
        return self.store.create_project(name, description)

    def create_task(
        self, project_id: str, title: str, description: str = "", priority: int = 50
    ):
        return self.store.create_task(project_id, title, description, priority)

    def dispatch(
        self, *, project_id: str, task_id: str, actor_id: str,
        action: str, payload: dict[str, Any], idempotency_key: str,
    ):
        if not self.authorizer.authorize(
            actor_id=actor_id, project_id=project_id, task_id=task_id,
            action=action, payload=payload,
        ):
            self.store.record_event(
                "project", project_id, "security.authorization_denied",
                {"actor_id": actor_id, "task_id": task_id, "action": action},
            )
            raise AuthorizationError("SCC denied execution before runtime dispatch")

        digest = self.store.digest_payload({
            "project_id": project_id, "task_id": task_id, "actor_id": actor_id,
            "action": action, "payload": payload,
        })
        request = OperationRequest(
            operation_id=new_id("op"), idempotency_key=idempotency_key,
            project_id=project_id, task_id=task_id, actor_id=actor_id,
            action=action, payload=payload, payload_digest=digest,
            created_at="",
        )
        operation, created = self.store.create_operation(request)
        if not created:
            return operation

        try:
            submitted = self.runtime.submit(request)
        except Exception:
            # The accepted operation remains durable. Caller must reconcile;
            # do not create a second operation or silently retry side effects.
            self.store.transition_operation(
                operation.operation_id, OperationStatus.UNKNOWN,
                error_code="RUNTIME_SUBMIT_UNCERTAIN",
            )
            raise

        try:
            runtime_status = OperationStatus(submitted.status)
        except ValueError:
            runtime_status = OperationStatus.UNKNOWN
        if runtime_status == OperationStatus.ACCEPTED:
            runtime_status = OperationStatus.QUEUED
        if runtime_status not in {
            OperationStatus.QUEUED, OperationStatus.RUNNING,
            OperationStatus.WAITING_APPROVAL, OperationStatus.WAITING_INPUT,
            OperationStatus.UNKNOWN, OperationStatus.FAILED,
        }:
            runtime_status = OperationStatus.UNKNOWN

        return self.store.transition_operation(
            operation.operation_id, runtime_status,
            runtime_name=submitted.runtime_name,
            runtime_execution_id=submitted.runtime_execution_id,
        )
