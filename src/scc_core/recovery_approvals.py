"""Durable, single-use operator approvals for bounded recovery execution."""
from __future__ import annotations

import hashlib
import json
from contextlib import closing
from dataclasses import dataclass
from typing import Iterable

from .errors import AuthorizationError, ConflictError, NotFoundError, ValidationError
from .execution_governance import ExecutionGovernanceStore, _now, _timestamp
from .models import new_id, utc_now
from .recovery_orchestrator import RecoveryPlan


@dataclass(frozen=True, slots=True)
class RecoveryApproval:
    approval_id: str
    approver_id: str
    reason: str
    approved_intent_ids: tuple[str, ...]
    plan_digest: str
    approved_at: str
    expires_at: str
    state: str


class RecoveryApprovalStore:
    """Persist immutable approval scope and one-time consumption state.

    Approval creation is not authentication: callers must derive approver_id
    from an authenticated principal before calling this store.
    """

    MAX_APPROVAL_TTL_SECONDS = 86400
    MAX_APPROVED_IDS = 100

    def __init__(self, governance: ExecutionGovernanceStore) -> None:
        if not isinstance(governance, ExecutionGovernanceStore):
            raise ValidationError("governance must be an ExecutionGovernanceStore")
        self.governance = governance
        with closing(self.governance._connect()) as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS recovery_approvals (
                    approval_id TEXT PRIMARY KEY,
                    approver_id TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    approved_ids_json TEXT NOT NULL,
                    plan_digest TEXT NOT NULL,
                    approved_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL
                );
                CREATE TRIGGER IF NOT EXISTS recovery_approvals_no_update
                    BEFORE UPDATE ON recovery_approvals
                    BEGIN SELECT RAISE(ABORT, 'recovery approvals are immutable'); END;
                CREATE TRIGGER IF NOT EXISTS recovery_approvals_no_delete
                    BEFORE DELETE ON recovery_approvals
                    BEGIN SELECT RAISE(ABORT, 'recovery approvals are immutable'); END;
                CREATE TABLE IF NOT EXISTS recovery_approval_state (
                    approval_id TEXT PRIMARY KEY REFERENCES recovery_approvals(approval_id),
                    state TEXT NOT NULL CHECK(state IN ('ACTIVE','CONSUMED','REVOKED')),
                    consumed_at TEXT,
                    revoked_at TEXT
                );
            """)

    @staticmethod
    def _plan_digest(plan: RecoveryPlan) -> str:
        if not isinstance(plan, RecoveryPlan):
            raise ValidationError("plan must be a RecoveryPlan")
        payload = {
            "discovered": plan.discovered,
            "eligible": plan.eligible,
            "eligible_intent_ids": list(plan.eligible_intent_ids),
            "blocked": plan.blocked,
            "counts": dict(sorted(plan.counts.items())),
            "assessments": [
                {
                    "intent_id": item.intent_id,
                    "intent_state": item.intent_state,
                    "budget_state": item.budget_state,
                    "classification": item.classification,
                    "recommended_action": item.recommended_action,
                    "runtime_name": item.runtime_name,
                    "runtime_execution_id": item.runtime_execution_id,
                    "claim_owner": item.claim_owner,
                    "claim_expires_at": item.claim_expires_at,
                }
                for item in plan.assessments
            ],
        }
        encoded = json.dumps(
            payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        ).encode("utf-8")
        return "sha256:" + hashlib.sha256(encoded).hexdigest()

    @staticmethod
    def _ids(values: Iterable[str]) -> tuple[str, ...]:
        if isinstance(values, (str, bytes)):
            raise ValidationError("approved_intent_ids must be a finite iterable")
        try:
            iterator = iter(values)
        except TypeError as exc:
            raise ValidationError("approved_intent_ids must be iterable") from exc
        from itertools import islice
        ids = tuple(islice(iterator, RecoveryApprovalStore.MAX_APPROVED_IDS + 1))
        if not ids or len(ids) > RecoveryApprovalStore.MAX_APPROVED_IDS:
            raise ValidationError("Approval must contain between 1 and 100 intent IDs")
        if any(not isinstance(item, str) or not item.strip() for item in ids):
            raise ValidationError("Every approved intent ID must be non-empty")
        if len(set(ids)) != len(ids):
            raise ValidationError("Duplicate approved intent IDs are not allowed")
        return ids

    def create(
        self,
        plan: RecoveryPlan,
        *,
        approved_intent_ids: Iterable[str],
        approver_id: str,
        reason: str,
        expires_at: str,
    ) -> RecoveryApproval:
        self._plan_digest(plan)
        ids = self._ids(approved_intent_ids)
        if not isinstance(approver_id, str) or not approver_id.strip():
            raise ValidationError("approver_id is required")
        if not isinstance(reason, str) or not reason.strip():
            raise ValidationError("reason is required")
        expiry = _timestamp(expires_at)
        now = _now()
        ttl = (expiry - now).total_seconds()
        if ttl <= 0 or ttl > self.MAX_APPROVAL_TTL_SECONDS:
            raise ValidationError("Approval expiry must be within the next 24 hours")
        allowed = set(plan.eligible_intent_ids)
        if any(item not in allowed for item in ids):
            raise AuthorizationError("Approval contains an ID outside the eligible plan")
        approval_id = new_id("rap")
        approved_at = utc_now()
        digest = self._plan_digest(plan)
        with closing(self.governance._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                """INSERT INTO recovery_approvals(
                    approval_id,approver_id,reason,approved_ids_json,plan_digest,
                    approved_at,expires_at
                ) VALUES(?,?,?,?,?,?,?)""",
                (approval_id, approver_id.strip(), reason.strip(),
                 json.dumps(ids, separators=(",", ":"), ensure_ascii=False),
                 digest, approved_at, expiry.isoformat(timespec="microseconds")),
            )
            conn.execute(
                "INSERT INTO recovery_approval_state(approval_id,state) VALUES(?,'ACTIVE')",
                (approval_id,),
            )
            self.governance._event(
                conn, "recovery_approval", approval_id,
                "recovery.approval_created",
                {
                    "approver_id": approver_id.strip(),
                    "reason": reason.strip(),
                    "approved_intent_ids": list(ids),
                    "plan_digest": digest,
                    "expires_at": expiry.isoformat(timespec="microseconds"),
                },
            )
            conn.commit()
        return RecoveryApproval(
            approval_id, approver_id.strip(), reason.strip(), ids, digest,
            approved_at, expiry.isoformat(timespec="microseconds"), "ACTIVE",
        )

    def get(self, approval_id: str) -> RecoveryApproval:
        with closing(self.governance._connect()) as conn:
            row = conn.execute(
                """SELECT a.*,s.state FROM recovery_approvals a
                   JOIN recovery_approval_state s USING(approval_id)
                   WHERE a.approval_id=?""", (approval_id,)
            ).fetchone()
        if row is None:
            raise NotFoundError(f"Recovery approval not found: {approval_id}")
        return RecoveryApproval(
            row["approval_id"], row["approver_id"], row["reason"],
            tuple(json.loads(row["approved_ids_json"])), row["plan_digest"],
            row["approved_at"], row["expires_at"], row["state"],
        )

    def record_execution_request(
        self, approval_id: str, *, executor_id: str,
    ) -> RecoveryApproval:
        """Append evidence that an authenticated principal requested execution."""
        if not isinstance(executor_id, str) or not executor_id.strip():
            raise ValidationError("executor_id is required")
        with closing(self.governance._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                """SELECT a.*,s.state FROM recovery_approvals a
                   JOIN recovery_approval_state s USING(approval_id)
                   WHERE a.approval_id=?""", (approval_id,)
            ).fetchone()
            if row is None:
                raise NotFoundError(f"Recovery approval not found: {approval_id}")
            if row["state"] != "ACTIVE":
                raise ConflictError("Only an active approval can receive an execution request")
            self.governance._event(
                conn, "recovery_approval", approval_id,
                "recovery.execution_requested",
                {
                    "executor_id": executor_id.strip(),
                    "approval_id": approval_id,
                    "approved_intent_ids": json.loads(row["approved_ids_json"]),
                },
            )
            conn.commit()
        return self.get(approval_id)

    def consume(self, approval_id: str, *, plan: RecoveryPlan) -> RecoveryApproval:
        digest = self._plan_digest(plan)
        with closing(self.governance._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            now = _now()
            row = conn.execute(
                """SELECT a.*,s.state FROM recovery_approvals a
                   JOIN recovery_approval_state s USING(approval_id)
                   WHERE a.approval_id=?""", (approval_id,)
            ).fetchone()
            if row is None:
                raise NotFoundError(f"Recovery approval not found: {approval_id}")
            if row["state"] != "ACTIVE":
                raise ConflictError("Recovery approval is not active or was already consumed")
            if _timestamp(row["expires_at"]) <= now:
                raise AuthorizationError("Recovery approval has expired")
            if row["plan_digest"] != digest:
                raise AuthorizationError("Recovery plan differs from approved snapshot")
            ids = tuple(json.loads(row["approved_ids_json"]))
            eligible_ids = set(plan.eligible_intent_ids)
            if any(item not in eligible_ids for item in ids):
                raise AuthorizationError("Approved IDs are no longer in the plan scope")
            consumed_at = utc_now()
            conn.execute(
                """UPDATE recovery_approval_state
                   SET state='CONSUMED',consumed_at=? WHERE approval_id=? AND state='ACTIVE'""",
                (consumed_at, approval_id),
            )
            if conn.execute("SELECT changes()").fetchone()[0] != 1:
                raise ConflictError("Recovery approval was concurrently consumed")
            self.governance._event(
                conn, "recovery_approval", approval_id,
                "recovery.approval_consumed",
                {"consumed_at": consumed_at, "approved_intent_ids": list(ids)},
            )
            conn.commit()
        return RecoveryApproval(
            row["approval_id"], row["approver_id"], row["reason"], ids,
            row["plan_digest"], row["approved_at"], row["expires_at"], "CONSUMED",
        )

    def revoke(self, approval_id: str, *, actor_id: str, reason: str) -> RecoveryApproval:
        if not isinstance(actor_id, str) or not actor_id.strip():
            raise ValidationError("actor_id is required")
        if not isinstance(reason, str) or not reason.strip():
            raise ValidationError("reason is required")
        with closing(self.governance._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                """SELECT a.*,s.state FROM recovery_approvals a
                   JOIN recovery_approval_state s USING(approval_id)
                   WHERE a.approval_id=?""", (approval_id,)
            ).fetchone()
            if row is None:
                raise NotFoundError(f"Recovery approval not found: {approval_id}")
            if row["state"] != "ACTIVE":
                raise ConflictError("Only an active recovery approval can be revoked")
            revoked_at = utc_now()
            conn.execute(
                """UPDATE recovery_approval_state SET state='REVOKED',revoked_at=?
                   WHERE approval_id=? AND state='ACTIVE'""",
                (revoked_at, approval_id),
            )
            self.governance._event(
                conn, "recovery_approval", approval_id,
                "recovery.approval_revoked",
                {"actor_id": actor_id.strip(), "reason": reason.strip(),
                 "revoked_at": revoked_at},
            )
            conn.commit()
        return self.get(approval_id)
