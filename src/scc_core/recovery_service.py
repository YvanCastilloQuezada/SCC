"""Authenticated-principal facade for SCC recovery governance.

This module is deliberately transport-agnostic. The caller must supply a
principal produced by a trusted authentication boundary; constructing a
principal from request-body fields is forbidden.
"""
from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass
from typing import Iterable

from .errors import AuthorizationError, ValidationError
from .recovery_approvals import RecoveryApproval, RecoveryApprovalStore
from .recovery_orchestrator import (
    ReconciliationBatchRunner,
    RecoveryExecution,
    RecoveryOrchestrator,
    RecoveryPlan,
)


@dataclass(frozen=True, slots=True)
class AuthenticatedPrincipal:
    """Identity assertion emitted by trusted authentication middleware."""

    principal_id: str
    permissions: frozenset[str]
    issuer: str

    def __post_init__(self) -> None:
        if not isinstance(self.principal_id, str) or not self.principal_id.strip():
            raise ValidationError("principal_id is required")
        if not isinstance(self.issuer, str) or not self.issuer.strip():
            raise ValidationError("principal issuer is required")
        if not isinstance(self.permissions, frozenset) or any(
            not isinstance(item, str) or not item.strip()
            for item in self.permissions
        ):
            raise ValidationError("permissions must be a frozenset of non-empty strings")


class RecoveryGovernanceService:
    """Enforce distinct permissions around planning, approval and execution.

    This service does not authenticate credentials. Its principal argument
    must come from a trusted authenticator and must never be populated from
    caller-controlled JSON, query parameters, or arbitrary headers.
    """

    PLAN = "recovery:plan"
    APPROVE = "recovery:approve"
    EXECUTE = "recovery:execute"
    REVOKE = "recovery:revoke"

    def __init__(
        self,
        orchestrator: RecoveryOrchestrator,
        approvals: RecoveryApprovalStore,
        worker: ReconciliationBatchRunner,
    ) -> None:
        if not isinstance(orchestrator, RecoveryOrchestrator):
            raise ValidationError("orchestrator must be a RecoveryOrchestrator")
        if not isinstance(approvals, RecoveryApprovalStore):
            raise ValidationError("approvals must be a RecoveryApprovalStore")
        if (isinstance(getattr(worker, "max_batch_size", None), bool)
                or not isinstance(getattr(worker, "max_batch_size", None), int)
                or worker.max_batch_size < 1
                or not callable(getattr(worker, "run_batch", None))):
            raise ValidationError("worker does not satisfy the bounded reconciliation contract")
        self.orchestrator = orchestrator
        self.approvals = approvals
        self.worker = worker

    @staticmethod
    def _require(principal: AuthenticatedPrincipal, permission: str) -> str:
        if not isinstance(principal, AuthenticatedPrincipal):
            raise AuthorizationError("A trusted authenticated principal is required")
        if permission not in principal.permissions:
            raise AuthorizationError("Principal lacks required recovery permission")
        return principal.principal_id

    def prepare(
        self,
        principal: AuthenticatedPrincipal,
        *,
        limit: int | None = None,
        offset: int = 0,
    ) -> RecoveryPlan:
        self._require(principal, self.PLAN)
        return self.orchestrator.prepare(limit=limit, offset=offset)

    def create_approval(
        self,
        principal: AuthenticatedPrincipal,
        *,
        plan: RecoveryPlan,
        approved_intent_ids: Iterable[str],
        reason: str,
        expires_at: str,
    ) -> RecoveryApproval:
        principal_id = self._require(principal, self.APPROVE)
        return self.approvals.create(
            plan,
            approved_intent_ids=approved_intent_ids,
            approver_id=principal_id,
            reason=reason,
            expires_at=expires_at,
        )

    def revoke_approval(
        self,
        principal: AuthenticatedPrincipal,
        *,
        approval_id: str,
        reason: str,
    ) -> RecoveryApproval:
        principal_id = self._require(principal, self.REVOKE)
        return self.approvals.revoke(
            approval_id, actor_id=principal_id, reason=reason,
        )

    def execute(
        self,
        principal: AuthenticatedPrincipal,
        *,
        plan: RecoveryPlan,
        approval_id: str,
    ) -> RecoveryExecution:
        principal_id = self._require(principal, self.EXECUTE)
        if not isinstance(approval_id, str) or not approval_id.strip():
            raise ValidationError("approval_id is required")
        approval = self.approvals.get(approval_id)
        if approval.state != "ACTIVE":
            raise AuthorizationError("Recovery approval is not active")
        governance = self.approvals.governance
        with closing(governance._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            governance._event(
                conn,
                "recovery_approval",
                approval_id,
                "recovery.execution_requested",
                {
                    "executor_id": principal_id,
                    "approval_id": approval_id,
                    "approved_intent_ids": list(approval.approved_intent_ids),
                },
            )
            conn.commit()
        return self.orchestrator.execute_with_approval(
            plan,
            approval_id=approval_id,
            approval_store=self.approvals,
            worker=self.worker,
        )
