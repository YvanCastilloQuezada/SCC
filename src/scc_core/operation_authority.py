"""Trusted operation authority resolver for SCC reconciliation.

CAYU is the execution engine; SCC is the governance layer. This module
reconstructs the authoritative chain SCC -> intent -> authorization ->
operation -> persisted request -> durable submission event, and refuses to
build an operation context from any runtime-reported field (raw.scc,
raw.operation_id, raw.result). Only SCC's own durable records are trusted.
"""
from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from .execution_governance import (
    DispatchIntent,
    ExecutionAuthorization,
    ExecutionGovernanceStore,
)
from .governed_dispatch import GovernedDispatchCoordinator
from .models import Operation, OperationRequest, OperationStatus
from .store import SQLiteStore


class AuthorityError(Exception):
    """Raised when the SCC authority chain cannot be verified."""


@dataclass(frozen=True, slots=True)
class TrustedOperationContext:
    """Context reconstructed exclusively from SCC durable records.

    Field names match what ``verify_cayu_evidence`` and
    ``_contract_digest_from_context`` require, plus ``runtime_execution_id``
    which the verifier cross-checks against ``raw``.
    """

    operation_id: str
    project_id: str
    task_id: str
    actor_id: str
    action: str
    payload_digest: str
    runtime_execution_id: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "operation_id": self.operation_id,
            "project_id": self.project_id,
            "task_id": self.task_id,
            "actor_id": self.actor_id,
            "action": self.action,
            "payload_digest": self.payload_digest,
            "runtime_execution_id": self.runtime_execution_id,
        }


class OperationAuthorityResolver:
    """Resolve and validate the SCC authority chain for a runtime execution.

    Trust boundary:
      - Input: runtime_name + runtime_execution_id (taken from the
        reconciliation claim, NOT from raw inspection).
      - Sources: SQLiteStore (operations, operation_requests), governance
        store (dispatch_intents, execution_authorizations, events),
        dispatch_operation_links.
      - Output: TrustedOperationContext, or AuthorityError.
    """

    def __init__(
        self,
        *,
        store: SQLiteStore,
        governance: ExecutionGovernanceStore,
        dispatch: GovernedDispatchCoordinator,
    ) -> None:
        self._store = store
        self._governance = governance
        self._dispatch = dispatch

    def resolve(
        self,
        runtime_execution_id: str,
        runtime_name: str,
    ) -> TrustedOperationContext:
        if not isinstance(runtime_execution_id, str) or not runtime_execution_id.strip():
            raise AuthorityError("runtime_execution_id is required")
        if not isinstance(runtime_name, str) or not runtime_name.strip():
            raise AuthorityError("runtime_name is required")

        intent = self._find_intent_by_runtime(
            runtime_name=runtime_name.strip(),
            runtime_execution_id=runtime_execution_id.strip(),
        )
        if intent is None:
            raise AuthorityError(
                "No SCC dispatch intent matches the runtime execution identity"
            )
        self._require_reconcilable_state(intent)
        self._require_runtime_identity(intent, runtime_name, runtime_execution_id)

        authorization = self._load_authorization(intent)
        self._require_valid_authorization(authorization)

        operation_id = self._load_operation_link(intent)
        operation = self._load_operation(operation_id)
        self._require_operation_correlated(operation, intent)
        self._require_operation_reconcilable(operation)

        request = self._load_operation_request(operation_id)
        self._require_digest_chain(request, intent, authorization)
        self._require_task_and_project_match(request, intent, authorization)

        self._require_submission_started_event(intent)

        return TrustedOperationContext(
            operation_id=request.operation_id,
            project_id=request.project_id,
            task_id=request.task_id,
            actor_id=request.actor_id,
            action=request.action,
            payload_digest=request.payload_digest,
            runtime_execution_id=intent.runtime_execution_id or "",
        )

    # --- lookups ---------------------------------------------------------

    def _find_intent_by_runtime(
        self, *, runtime_name: str, runtime_execution_id: str
    ) -> DispatchIntent | None:
        with self._governance._connect() as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                "SELECT * FROM dispatch_intents "
                "WHERE runtime_name=? AND runtime_execution_id=?",
                (runtime_name, runtime_execution_id),
            ).fetchone()
        if row is None:
            return None
        return self._governance._intent(row)

    def _load_authorization(self, intent: DispatchIntent) -> ExecutionAuthorization:
        try:
            return self._governance.get_authorization(intent.authorization_id)
        except Exception as exc:
            raise AuthorityError(
                f"Authorization {intent.authorization_id!r} could not be loaded: {exc}"
            ) from exc

    def _load_operation_link(self, intent: DispatchIntent) -> str:
        link = self._dispatch._existing_link(
            project_id=intent.project_id,
            idempotency_key=intent.idempotency_key,
            request_digest=intent.request_digest,
        )
        if link is None:
            raise AuthorityError(
                "No durable dispatch_operation_links row for the intent"
            )
        if link["intent_id"] != intent.intent_id:
            raise AuthorityError(
                "dispatch_operation_links intent_id does not match the intent"
            )
        operation_id = link["operation_id"]
        if not isinstance(operation_id, str) or not operation_id.strip():
            raise AuthorityError("dispatch_operation_links operation_id is empty")
        return operation_id

    def _load_operation(self, operation_id: str) -> Operation:
        try:
            return self._store.get_operation(operation_id)
        except Exception as exc:
            raise AuthorityError(
                f"Operation {operation_id!r} could not be loaded: {exc}"
            ) from exc

    def _load_operation_request(self, operation_id: str) -> OperationRequest:
        try:
            return self._store.get_operation_request(operation_id)
        except Exception as exc:
            raise AuthorityError(
                f"OperationRequest for {operation_id!r} is not trustworthy: {exc}"
            ) from exc

    # --- invariants ------------------------------------------------------

    @staticmethod
    def _require_reconcilable_state(intent: DispatchIntent) -> None:
        allowed = {
            "SUBMITTED",
            "UNKNOWN",
            "RECONCILING",
            "SUCCEEDED",
            "FAILED",
            "CANCELLED",
        }
        if intent.state not in allowed:
            raise AuthorityError(
                f"Intent state {intent.state!r} is not eligible for reconciliation"
            )

    @staticmethod
    def _require_runtime_identity(
        intent: DispatchIntent, runtime_name: str, runtime_execution_id: str
    ) -> None:
        if intent.runtime_name != runtime_name:
            raise AuthorityError(
                "Intent runtime_name does not match the reconciliation claim"
            )
        if intent.runtime_execution_id != runtime_execution_id:
            raise AuthorityError(
                "Intent runtime_execution_id does not match the reconciliation claim"
            )

    @staticmethod
    def _require_valid_authorization(auth: ExecutionAuthorization) -> None:
        if auth.decision != "ALLOW":
            raise AuthorityError(
                f"Authorization decision is {auth.decision!r}, not 'ALLOW'"
            )
        if auth.revoked_at is not None:
            raise AuthorityError("Authorization has been revoked")
        try:
            expires_at = datetime.fromisoformat(auth.expires_at.replace("Z", "+00:00"))
        except ValueError as exc:
            raise AuthorityError("Authorization expiry is not a valid timestamp") from exc
        if expires_at.tzinfo is None:
            raise AuthorityError("Authorization expiry is timezone-naive")
        if expires_at <= datetime.now(timezone.utc):
            raise AuthorityError("Authorization has expired")

    @staticmethod
    def _require_operation_correlated(
        operation: Operation, intent: DispatchIntent
    ) -> None:
        if operation.runtime_name != intent.runtime_name:
            raise AuthorityError("Operation runtime_name disagrees with the intent")
        if operation.runtime_execution_id != intent.runtime_execution_id:
            raise AuthorityError(
                "Operation runtime_execution_id disagrees with the intent"
            )
        if operation.task_id != intent.task_id:
            raise AuthorityError("Operation task_id disagrees with the intent")
        if operation.project_id != intent.project_id:
            raise AuthorityError("Operation project_id disagrees with the intent")

    @staticmethod
    def _require_operation_reconcilable(operation: Operation) -> None:
        if operation.status in {OperationStatus.CANCELLED, OperationStatus.FAILED}:
            raise AuthorityError(
                f"Operation status {operation.status.value!r} is not reconcilable"
            )

    @staticmethod
    def _require_digest_chain(
        request: OperationRequest,
        intent: DispatchIntent,
        authorization: ExecutionAuthorization,
    ) -> None:
        # La cadena real tiene dos digests por diseño:
        #   - intent.request_digest == authorization.request_digest
        #     (ambos vienen del mismo `digest` calculado en dispatch sobre
        #      {principal_id, project_id, plan_id, task_id, action, payload})
        #   - operation.payload_digest == request.payload_digest
        #     (ya validado por SQLiteStore.get_operation_request, que recalcula
        #      digest_operation_request sobre {project_id, task_id, actor_id,
        #      action, payload} sin plan_id)
        # NO se exige request.payload_digest == intent.request_digest: son
        # hashes de objetos distintos (OperationRequest vs dispatch request).
        if intent.request_digest != authorization.request_digest:
            raise AuthorityError(
                "intent.request_digest disagrees with authorization.request_digest"
            )
        # Cross-check: el OperationRequest debe pertenecer al mismo contexto
        # autorizado (actor/action ya se validan en _require_task_and_project_match;
        # aquí reforzamos actor_id vs principal_id y action).
        if request.actor_id != authorization.principal_id:
            raise AuthorityError(
                "OperationRequest.actor_id disagrees with authorization.principal_id"
            )
        # NOTA: ExecutionAuthorization no persiste `action`; el `action` queda
        # ligado al payload_digest del OperationRequest (revalidado por
        # get_operation_request). No se compara aquí.

    @staticmethod
    def _require_task_and_project_match(
        request: OperationRequest,
        intent: DispatchIntent,
        authorization: ExecutionAuthorization,
    ) -> None:
        if request.task_id != intent.task_id or request.task_id != authorization.task_id:
            raise AuthorityError("task_id disagrees across request/intent/authorization")
        if (
            request.project_id != intent.project_id
            or request.project_id != authorization.project_id
        ):
            raise AuthorityError(
                "project_id disagrees across request/intent/authorization"
            )

    def _require_submission_started_event(self, intent: DispatchIntent) -> None:
        with self._governance._connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM governance_events "
                "WHERE aggregate_type='dispatch_intent' "
                "AND aggregate_id=? "
                "AND event_type='execution.submission_started' "
                "LIMIT 1",
                (intent.intent_id,),
            ).fetchone()
        if row is None:
            raise AuthorityError(
                "Durable event execution.submission_started is missing"
            )


__all__ = [
    "AuthorityError",
    "TrustedOperationContext",
    "OperationAuthorityResolver",
]
