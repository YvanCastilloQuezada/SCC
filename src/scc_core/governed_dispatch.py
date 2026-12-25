"""Governed dispatch coordinator.

This component composes SCC's existing governance, budget, planning,
operation-store and runtime contracts. It does not implement a new
authorization engine or an identity provider.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol

from .budget_ledger import BudgetLedger
from .errors import AuthorizationError, ConflictError, ValidationError
from .execution_governance import ExecutionGovernanceStore
from .models import OperationRequest, OperationStatus, TaskStatus, new_id
from .planning import DependencyPlanner
from .project_director import ProjectDirectorStore
from .runtime import RuntimeAdapter
from .store import SQLiteStore


@dataclass(frozen=True, slots=True)
class DispatchPolicyDecision:
    decision: str
    policy_version: str
    limits: dict[str, Any]
    expires_at: str
    reserved_tokens: int | None = None
    reserved_cost_microunits: int | None = None


class ExecutionPolicy(Protocol):
    def evaluate(
        self,
        *,
        principal_id: str,
        project_id: str,
        plan_id: str,
        task_id: str,
        action: str,
        payload: dict[str, Any],
        request_digest: str,
        motor_id: str | None = None,
    ) -> DispatchPolicyDecision:
        ...


class DenyByDefaultExecutionPolicy:
    """No execution is authorized unless a real policy is injected."""

    def evaluate(self, **_: Any) -> DispatchPolicyDecision:
        now = datetime.now(timezone.utc)
        return DispatchPolicyDecision(
            decision="DENY",
            policy_version="deny-by-default-v1",
            limits={},
            expires_at=now.isoformat(),
        )


class GovernedDispatchCoordinator:
    """Coordinates one governed submission through existing SCC stores."""

    def __init__(
        self,
        *,
        store: SQLiteStore,
        runtime: RuntimeAdapter,
        governance: ExecutionGovernanceStore | None = None,
        budget: BudgetLedger | None = None,
        director: ProjectDirectorStore | None = None,
        policy: ExecutionPolicy | None = None,
        execution_enabled: bool = False,
        worker_id: str = "scc-governed-dispatch",
        lease_seconds: int = 60,
    ) -> None:
        self.store = store
        self.runtime = runtime
        self.policy = policy or DenyByDefaultExecutionPolicy()
        self.execution_enabled = execution_enabled
        self.worker_id = worker_id
        self.lease_seconds = lease_seconds

        database = getattr(store, "database", None)
        if not isinstance(database, (str, Path)) or str(database) == ":memory:":
            raise ValueError(
                "Governed dispatch requires the canonical file-backed SCC database"
            )

        self.database = str(database)
        self.governance = governance or ExecutionGovernanceStore(self.database)
        self.budget = budget or BudgetLedger(self.database)
        self.director = director or ProjectDirectorStore(self.database)

        for component in (self.governance, self.budget, self.director):
            component_database = getattr(component, "database", None)
            if component_database is not None and str(component_database) != self.database:
                raise ValueError(
                    "All governed dispatch stores must use the canonical SCC database"
                )

        if not isinstance(worker_id, str) or not worker_id.strip():
            raise ValueError("worker_id is required")
        if (
            isinstance(lease_seconds, bool)
            or not isinstance(lease_seconds, int)
            or not 1 <= lease_seconds <= 3600
        ):
            raise ValueError("lease_seconds must be between 1 and 3600")

        self._initialize_link_store()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(
            self.database,
            timeout=10.0,
            isolation_level=None,
        )
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA busy_timeout=10000")
        return connection

    def _initialize_link_store(self) -> None:
        with closing(self._connect()) as connection:
            connection.execute("""
                CREATE TABLE IF NOT EXISTS dispatch_operation_links (
                    operation_id TEXT PRIMARY KEY,
                    intent_id TEXT NOT NULL UNIQUE,
                    project_id TEXT NOT NULL,
                    idempotency_key TEXT NOT NULL,
                    request_digest TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    UNIQUE(project_id, idempotency_key)
                )
            """)

    def _link_operation(
        self,
        *,
        operation_id: str,
        intent_id: str,
        project_id: str,
        idempotency_key: str,
        request_digest: str,
    ) -> None:
        with closing(self._connect()) as connection:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                """
                SELECT operation_id,intent_id,request_digest
                FROM dispatch_operation_links
                WHERE project_id=? AND idempotency_key=?
                """,
                (project_id, idempotency_key),
            ).fetchone()

            if existing is not None:
                if (
                    existing["operation_id"] != operation_id
                    or existing["intent_id"] != intent_id
                    or existing["request_digest"] != request_digest
                ):
                    raise ConflictError(
                        "Operation idempotency key is already linked to another intent"
                    )
                connection.commit()
                return

            connection.execute(
                """
                INSERT INTO dispatch_operation_links(
                    operation_id,intent_id,project_id,idempotency_key,
                    request_digest,created_at
                ) VALUES(?,?,?,?,?,?)
                """,
                (
                    operation_id,
                    intent_id,
                    project_id,
                    idempotency_key,
                    request_digest,
                    datetime.now(timezone.utc).isoformat(),
                ),
            )
            connection.commit()

    def _existing_link(
        self,
        *,
        project_id: str,
        idempotency_key: str,
        request_digest: str,
    ) -> sqlite3.Row | None:
        with closing(self._connect()) as connection:
            row = connection.execute(
                """
                SELECT operation_id,intent_id,request_digest
                FROM dispatch_operation_links
                WHERE project_id=? AND idempotency_key=?
                """,
                (project_id, idempotency_key),
            ).fetchone()

        if row is not None and row["request_digest"] != request_digest:
            raise ConflictError(
                "Idempotency key reused with a different request"
            )
        return row

    def _validate_plan_readiness(
        self,
        *,
        project_id: str,
        plan_id: str,
        task_id: str,
    ) -> None:
        plan = self.director.get_plan_revision(plan_id)

        if plan.project_id != project_id:
            raise AuthorizationError("Plan does not belong to the requested project")

        if plan.status != "PUBLISHED":
            raise AuthorizationError("Execution requires a published plan revision")

        planned_tasks = self.director.get_plan_tasks(plan_id)
        planned_ids = {item.task_id for item in planned_tasks}

        if task_id not in planned_ids:
            raise AuthorizationError("Task does not belong to the published plan")

        completed_ids = set()

        for planned_task in planned_tasks:
            task = self.store.get_task(planned_task.task_id)

            if task.project_id != project_id:
                raise AuthorizationError("Plan contains a task from another project")

            if task.status == TaskStatus.DONE:
                completed_ids.add(task.task_id)

        ready = DependencyPlanner.ready_tasks(
            planned_tasks,
            completed_task_ids=completed_ids,
        )
        ready_ids = set(ready)

        if task_id not in ready_ids:
            raise ConflictError(
                "Task is not READY: one or more dependencies remain incomplete"
            )

    @staticmethod
    def _validate_policy_decision(
        decision: DispatchPolicyDecision,
    ) -> None:
        if not isinstance(decision, DispatchPolicyDecision):
            raise ValidationError("Policy must return DispatchPolicyDecision")

        if decision.decision not in {"ALLOW", "DENY", "REQUIRES_APPROVAL"}:
            raise ValidationError("Policy returned an unsupported decision")

        if not isinstance(decision.policy_version, str) or not decision.policy_version.strip():
            raise ValidationError("Policy version is required")

        if not isinstance(decision.limits, dict):
            raise ValidationError("Policy limits must be an object")

        try:
            expiry = datetime.fromisoformat(
                decision.expires_at.replace("Z", "+00:00")
            )
        except (AttributeError, TypeError, ValueError):
            raise ValidationError("Policy expiry must be an ISO-8601 timestamp") from None

        if expiry.tzinfo is None:
            raise ValidationError("Policy expiry must include a timezone")

        if expiry <= datetime.now(timezone.utc):
            raise ValidationError("Policy decision has already expired")

        for field, value in (
            ("reserved_tokens", decision.reserved_tokens),
            ("reserved_cost_microunits", decision.reserved_cost_microunits),
        ):
            if value is not None and (
                isinstance(value, bool) or not isinstance(value, int) or value <= 0
            ):
                raise ValidationError(f"{field} must be a positive integer")

        if "max_tokens" in decision.limits and decision.reserved_tokens is None:
            raise ValidationError(
                "Token-limited authorization requires an explicit token reservation"
            )

        if (
            "max_cost_microunits" in decision.limits
            and decision.reserved_cost_microunits is None
        ):
            raise ValidationError(
                "Cost-limited authorization requires an explicit cost reservation"
            )

    @staticmethod
    def _submission_status(status: str) -> OperationStatus:
        return {
            "ACCEPTED": OperationStatus.QUEUED,
            "QUEUED": OperationStatus.QUEUED,
            "RUNNING": OperationStatus.RUNNING,
            "WAITING_APPROVAL": OperationStatus.WAITING_APPROVAL,
            "WAITING_INPUT": OperationStatus.WAITING_INPUT,
            "SUCCEEDED": OperationStatus.SUCCEEDED,
            "FAILED": OperationStatus.FAILED,
            "CANCELLED": OperationStatus.CANCELLED,
            "UNKNOWN": OperationStatus.UNKNOWN,
        }.get(status, OperationStatus.UNKNOWN)

    def _evaluate_policy(
        self, *, principal_id: str, project_id: str, plan_id: str,
        task_id: str, action: str, payload: dict[str, Any], digest: str,
        motor_id: str | None = None,
    ) -> DispatchPolicyDecision:
        decision = self.policy.evaluate(
            principal_id=principal_id,
            project_id=project_id,
            motor_id=motor_id,
            plan_id=plan_id,
            task_id=task_id,
            action=action,
            payload=payload,
            request_digest=digest,
        )
        self._validate_policy_decision(decision)
        if decision.decision != "ALLOW":
            raise AuthorizationError("Execution policy did not authorize dispatch")
        return decision

    def _recover_ambiguous_submission(self, *, intent, operation):
        """Repeat only the same persisted operation against Cayu's exact receipt."""
        claim = self.governance.claim_submission_recovery(
            intent.intent_id,
            worker_id=self.worker_id,
            lease_seconds=self.lease_seconds,
        )
        self.governance.mark_submission_started(
            intent.intent_id,
            worker_id=self.worker_id,
            fencing_token=claim.fencing_token,
        )
        request = self.store.get_operation_request(operation.operation_id)
        try:
            submitted = self.runtime.submit(request)
        except Exception:
            self.governance.mark_submission_unknown(
                intent.intent_id,
                worker_id=self.worker_id,
                fencing_token=claim.fencing_token,
            )
            self.store.transition_operation(
                operation.operation_id,
                OperationStatus.UNKNOWN,
                error_code="RUNTIME_SUBMIT_UNCERTAIN",
            )
            raise
        self.governance.record_runtime_submission(
            intent.intent_id,
            runtime_name=submitted.runtime_name,
            runtime_execution_id=submitted.runtime_execution_id,
            status=submitted.status,
        )
        return self.store.transition_operation(
            operation.operation_id,
            self._submission_status(submitted.status),
            runtime_name=submitted.runtime_name,
            runtime_execution_id=submitted.runtime_execution_id,
        )

    def get_intent_for_operation(self, operation_id: str):
        """Resolve the durable dispatch intent linked to one SCC operation."""
        if not isinstance(operation_id, str) or not operation_id.strip():
            raise ValidationError("operation_id is required")
        with closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT intent_id FROM dispatch_operation_links WHERE operation_id=?",
                (operation_id,),
            ).fetchone()
        if row is None:
            raise ConflictError("No governed dispatch intent is linked to this operation")
        return self.governance.get_intent(row["intent_id"])

    def dispatch(
        self,
        *,
        principal_id: str,
        project_id: str,
        plan_id: str,
        task_id: str,
        action: str,
        payload: dict[str, Any],
        idempotency_key: str,
        authorization_id: str | None = None,
        authorization_request_digest: str | None = None,
        motor_id: str | None = None,
    ):
        if not self.execution_enabled:
            raise AuthorizationError(
                "Governed runtime execution is disabled by configuration"
            )

        if not isinstance(principal_id, str) or not principal_id.strip():
            raise AuthorizationError("A trusted principal is required")

        if not isinstance(payload, dict):
            raise ValidationError("payload must be an object")

        if not isinstance(idempotency_key, str) or not idempotency_key.strip():
            raise ValidationError("idempotency_key is required")

        self._validate_plan_readiness(
            project_id=project_id,
            plan_id=plan_id,
            task_id=task_id,
        )

        request_data = {
            "principal_id": principal_id,
            "project_id": project_id,
            "plan_id": plan_id,
            "task_id": task_id,
            "action": action,
            "payload": payload,
        }
        digest = self.store.digest_payload(request_data)

        # Resolve an existing logical operation before creating another authorization.
        # Stable retries are read-only; ambiguous submissions may only be repeated
        # after a fresh ALLOW decision and under the original durable authorization.
        existing_link = self._existing_link(
            project_id=project_id,
            idempotency_key=idempotency_key,
            request_digest=digest,
        )
        if existing_link is not None:
            existing_operation = self.store.get_operation(existing_link["operation_id"])
            intent = self.governance.get_intent(existing_link["intent_id"])
            if (
                intent.project_id != project_id
                or intent.idempotency_key != idempotency_key
                or intent.request_digest != (
                    authorization_request_digest
                    if authorization_id is not None else digest
                )
                or existing_operation.operation_id != existing_link["operation_id"]
            ):
                raise ConflictError("Operation and dispatch intent correlation mismatch")
            authorization = self.governance.get_authorization(intent.authorization_id)
            if authorization_id is not None and authorization.authorization_id != authorization_id:
                raise ConflictError("Retry attempted to substitute the approved authorization")
            if authorization_id is not None:
                allowed_motor_ids = authorization.limits.get("allowed_motor_ids", [])
                if not isinstance(motor_id, str) or motor_id not in allowed_motor_ids:
                    raise AuthorizationError("Persisted authorization does not allow this execution motor")
            if intent.runtime_execution_id is None and intent.state in {
                "SUBMISSION_STARTED", "UNKNOWN"
            }:
                if authorization_id is None:
                    # Legacy policy-driven dispatch retains its policy recheck.
                    # Snapshot dispatch is different: it must consume the exact
                    # persisted approval and must not create a second decision.
                    self._evaluate_policy(
                        principal_id=principal_id,
                        project_id=project_id,
                        plan_id=plan_id,
                        task_id=task_id,
                        action=action,
                        payload=payload,
                        digest=digest,
                        motor_id=motor_id,
                    )
                return self._recover_ambiguous_submission(
                    intent=intent,
                    operation=existing_operation,
                )
            return existing_operation

        if authorization_id is not None:
            if not isinstance(authorization_request_digest, str) or not authorization_request_digest.strip():
                raise AuthorizationError("The exact approved Snapshot request digest is required")
            authorization = self.governance.get_authorization(authorization_id)
            if (
                authorization.project_id != project_id
                or authorization.plan_id != plan_id
                or authorization.task_id != task_id
                or authorization.principal_id != principal_id
                or authorization.decision != "ALLOW"
                or authorization.revoked_at is not None
                or authorization.request_digest != authorization_request_digest
            ):
                raise AuthorizationError("Persisted authorization does not match this Snapshot dispatch")
            if action not in authorization.limits.get("allowed_actions", []):
                raise AuthorizationError("Persisted authorization does not allow this action")
            allowed_motor_ids = authorization.limits.get("allowed_motor_ids", [])
            if not isinstance(motor_id, str) or not motor_id.strip():
                raise AuthorizationError("Snapshot dispatch requires an authenticated execution motor")
            if motor_id not in allowed_motor_ids:
                raise AuthorizationError("Persisted authorization does not allow this execution motor")
            policy_decision = DispatchPolicyDecision(
                decision=authorization.decision,
                policy_version=authorization.policy_version,
                limits=authorization.limits,
                expires_at=authorization.expires_at,
                reserved_tokens=authorization.limits.get("max_tokens"),
                reserved_cost_microunits=authorization.limits.get("max_cost_microunits"),
            )
            self._validate_policy_decision(policy_decision)
        else:
            if authorization_request_digest is not None:
                raise ValidationError("authorization_request_digest requires authorization_id")
            policy_decision = self._evaluate_policy(
                principal_id=principal_id,
                project_id=project_id,
                plan_id=plan_id,
                task_id=task_id,
                action=action,
                payload=payload,
                digest=digest,
                motor_id=motor_id,
            )
            authorization = self.governance.authorize(
                project_id=project_id,
                plan_id=plan_id,
                task_id=task_id,
                principal_id=principal_id,
                decision=policy_decision.decision,
                policy_version=policy_decision.policy_version,
                limits=policy_decision.limits,
                expires_at=policy_decision.expires_at,
                request_digest=digest,
            )

        intent, created = self.governance.create_intent(
            authorization.authorization_id,
            idempotency_key=idempotency_key,
            request_digest=(
                authorization_request_digest if authorization_id is not None else digest
            ),
            authorization_request_digest=(
                authorization_request_digest if authorization_id is not None else digest
            ),
        )

        existing_link = self._existing_link(
            project_id=project_id,
            idempotency_key=idempotency_key,
            request_digest=digest,
        )
        if existing_link is not None:
            existing_operation = self.store.get_operation(existing_link["operation_id"])
            if existing_link["intent_id"] != intent.intent_id:
                raise ConflictError("Operation and dispatch intent correlation mismatch")
            return existing_operation

        if not created and intent.state != "PREPARED":
            raise ConflictError(
                "Existing dispatch intent has advanced; automatic resubmission is forbidden"
            )

        claim = self.governance.claim_intent(
            intent.intent_id,
            worker_id=self.worker_id,
            lease_seconds=self.lease_seconds,
        )

        if "max_tokens" in policy_decision.limits or (
            "max_cost_microunits" in policy_decision.limits
        ):
            self.budget.reserve(
                intent.intent_id,
                reserved_tokens=policy_decision.reserved_tokens,
                reserved_cost_microunits=policy_decision.reserved_cost_microunits,
            )

        runtime_payload = dict(payload)
        if authorization_id is not None:
            # CAYU receives the durable SCC intent reference and the original
            # approved-request digest. Neither value changes the approved content.
            runtime_payload["dispatch_intent_ref"] = intent.intent_id
            runtime_payload["request_digest"] = authorization_request_digest
        operation_id = new_id("op")
        if authorization_id is not None:
            runtime_payload["operation_id"] = operation_id
        request = OperationRequest(
            operation_id=operation_id,
            idempotency_key=idempotency_key,
            project_id=project_id,
            task_id=task_id,
            actor_id=principal_id,
            action=action,
            payload=runtime_payload,
            payload_digest=self.store.digest_payload({
                "project_id": project_id,
                "task_id": task_id,
                "actor_id": principal_id,
                "action": action,
                "payload": runtime_payload,
            }),
            created_at="",
        )

        operation, operation_created = self.store.create_operation(request)

        if not operation_created:
            raise ConflictError(
                "An operation already exists without a verified governed correlation"
            )

        self._link_operation(
            operation_id=operation.operation_id,
            intent_id=intent.intent_id,
            project_id=project_id,
            idempotency_key=idempotency_key,
            request_digest=digest,
        )

        self.governance.mark_submission_started(
            intent.intent_id,
            worker_id=self.worker_id,
            fencing_token=claim.fencing_token,
        )

        try:
            submitted = self.runtime.submit(request)
        except Exception:
            # Keep the reservation RESERVED: the exact Cayu operation_id can be
            # retried safely to recover a lost acknowledgement. Marking budget
            # UNKNOWN here would make the reservation impossible to re-use.
            self.governance.mark_submission_unknown(
                intent.intent_id,
                worker_id=self.worker_id,
                fencing_token=claim.fencing_token,
            )
            self.store.transition_operation(
                operation.operation_id,
                OperationStatus.UNKNOWN,
                error_code="RUNTIME_SUBMIT_UNCERTAIN",
            )
            raise

        self.governance.record_runtime_submission(
            intent.intent_id,
            runtime_name=submitted.runtime_name,
            runtime_execution_id=submitted.runtime_execution_id,
            status=submitted.status,
        )

        return self.store.transition_operation(
            operation.operation_id,
            self._submission_status(submitted.status),
            runtime_name=submitted.runtime_name,
            runtime_execution_id=submitted.runtime_execution_id,
        )
