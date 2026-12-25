"""Application service coordinating SCC authority and external execution."""

from __future__ import annotations

from typing import Any, Protocol

from .errors import AuthorizationError
from .models import OperationRequest, OperationStatus, new_id
from .runtime import RuntimeAdapter
from .store import SQLiteStore
from .governed_dispatch import GovernedDispatchCoordinator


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
        *,
        governed_dispatch: GovernedDispatchCoordinator | None = None,
    ) -> None:
        self.store = store
        self.runtime = runtime
        # Compatibility attribute only: it cannot authorize direct runtime calls.
        self.authorizer = authorizer or DenyByDefaultAuthorizer()
        self.governed_dispatch = governed_dispatch

    def create_project(self, name: str, description: str = ""):
        return self.store.create_project(name, description)

    def create_task(
        self, project_id: str, title: str, description: str = "", priority: int = 50
    ):
        return self.store.create_task(project_id, title, description, priority)

    def dispatch(
        self, *, project_id: str, plan_id: str, task_id: str,
        principal_id: str, action: str, payload: dict[str, Any],
        idempotency_key: str,
        authorization_id: str | None = None,
        authorization_request_digest: str | None = None,
        motor_id: str | None = None,
    ):
        if self.governed_dispatch is None:
            raise AuthorizationError(
                "SCC governed dispatch is not configured; direct runtime dispatch is disabled"
            )
        return self.governed_dispatch.dispatch(
            principal_id=principal_id,
            project_id=project_id,
            plan_id=plan_id,
            task_id=task_id,
            action=action,
            payload=payload,
            idempotency_key=idempotency_key,
            authorization_id=authorization_id,
            authorization_request_digest=authorization_request_digest,
            motor_id=motor_id,
        )
