"""Durable, fail-closed execution governance primitives for SCC.

This module records authorization and dispatch intent. It deliberately does
not call Cayu or start workers. All mutations are transactional in SQLite.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from .errors import AuthorizationError, ConflictError, NotFoundError, ValidationError
from .store import SQLiteStore
from .models import new_id, utc_now


def opportunity_request_digest(
    *,
    project_id: str,
    plan_id: str,
    scc_task_id: str,
    request_id: str,
    idea: str,
    context: dict[str, Any] | None = None,
) -> str:
    """Canonical digest for human pre-approval, excluding its generated reference.

    authorization_ref is deliberately omitted because the reference is generated
    only after the approval record is persisted. The full operation digest still
    binds authorization_ref when GovernedDispatchCoordinator creates the task.
    """
    values = {
        "project_id": project_id,
        "plan_id": plan_id,
        "scc_task_id": scc_task_id,
        "request_id": request_id,
        "idea": idea,
        "context": {} if context is None else context,
    }
    for key in ("project_id", "plan_id", "scc_task_id", "request_id", "idea"):
        if not isinstance(values[key], str) or not values[key].strip():
            raise ValidationError(f"{key} must be a non-empty string")
    if not isinstance(values["context"], dict):
        raise ValidationError("context must be an object")
    try:
        encoded = json.dumps(
            values,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise ValidationError("Opportunity request context must be canonical JSON") from exc
    return hashlib.sha256(encoded).hexdigest()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _timestamp(value: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (TypeError, ValueError) as exc:
        raise ValidationError("Timestamp must be valid ISO-8601") from exc
    if parsed.tzinfo is None:
        raise ValidationError("Timestamp must include a timezone")
    return parsed.astimezone(timezone.utc)


@dataclass(frozen=True, slots=True)
class ExecutionAuthorization:
    authorization_id: str
    project_id: str
    plan_id: str
    task_id: str
    principal_id: str
    decision: str
    policy_version: str
    approved_by: str
    limits: dict[str, Any]
    request_digest: str
    decided_at: str
    expires_at: str
    revoked_at: str | None
    revocation_reason: str | None


@dataclass(frozen=True, slots=True)
class DispatchIntent:
    intent_id: str
    authorization_id: str
    project_id: str
    plan_id: str
    task_id: str
    idempotency_key: str
    request_digest: str
    state: str
    claim_owner: str | None
    claim_expires_at: str | None
    fencing_token: int
    attempt_number: int
    created_at: str
    updated_at: str
    runtime_name: str | None
    runtime_execution_id: str | None


class ExecutionGovernanceStore:
    """SQLite persistence for authorization decisions and safe worker claims."""

    SCHEMA_VERSION = 4
    ALLOWED_LIMITS = {
        "max_concurrency", "max_task_count", "deadline_at",
        "max_wall_seconds", "max_tokens", "max_cost_microunits",
        "allowed_actions", "allowed_motor_ids",
    }

    def __init__(self, database: str | Path) -> None:
        self.database = str(database)
        if self.database != ":memory:":
            Path(self.database).expanduser().parent.mkdir(parents=True, exist_ok=True)
        # Ensure the canonical SCC tables exist before governance foreign keys.
        SQLiteStore(self.database)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.database, timeout=10.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=10000")
        if self.database != ":memory:":
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=FULL")
        return conn

    def _initialize(self) -> None:
        with closing(self._connect()) as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS governance_meta (
                    key TEXT PRIMARY KEY, value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS execution_authorizations (
                    authorization_id TEXT PRIMARY KEY,
                    project_id TEXT NOT NULL REFERENCES projects(project_id),
                    plan_id TEXT NOT NULL REFERENCES plan_revisions(plan_id),
                    task_id TEXT NOT NULL REFERENCES tasks(task_id),
                    principal_id TEXT NOT NULL,
                    decision TEXT NOT NULL CHECK(decision IN ('ALLOW','DENY','REQUIRES_APPROVAL')),
                    policy_version TEXT NOT NULL,
                    approved_by TEXT NOT NULL,
                    limits_json TEXT NOT NULL,
                    request_digest TEXT NOT NULL,
                    decided_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    revoked_at TEXT,
                    revocation_reason TEXT,
                    UNIQUE(authorization_id, project_id, plan_id, task_id)
                );
                CREATE INDEX IF NOT EXISTS idx_auth_scope
                    ON execution_authorizations(project_id, plan_id, task_id, decided_at);
                CREATE TABLE IF NOT EXISTS dispatch_intents (
                    intent_id TEXT PRIMARY KEY,
                    authorization_id TEXT NOT NULL,
                    project_id TEXT NOT NULL,
                    plan_id TEXT NOT NULL,
                    task_id TEXT NOT NULL,
                    idempotency_key TEXT NOT NULL,
                    request_digest TEXT NOT NULL,
                    state TEXT NOT NULL CHECK(state IN (
                        'PREPARED','CLAIMED','SUBMISSION_STARTED','SUBMITTED',
                        'RECONCILING','UNKNOWN','SUCCEEDED','FAILED','CANCELLED'
                    )),
                    runtime_name TEXT,
                    runtime_execution_id TEXT,
                    reconciliation_evidence_digest TEXT,
                    claim_owner TEXT,
                    claim_expires_at TEXT,
                    fencing_token INTEGER NOT NULL DEFAULT 0 CHECK(fencing_token >= 0),
                    attempt_number INTEGER NOT NULL DEFAULT 0 CHECK(attempt_number >= 0),
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY(authorization_id,project_id,plan_id,task_id)
                      REFERENCES execution_authorizations(
                        authorization_id,project_id,plan_id,task_id
                      ),
                    UNIQUE(project_id,idempotency_key)
                );
                CREATE INDEX IF NOT EXISTS idx_intents_claim
                    ON dispatch_intents(state,claim_expires_at,created_at);
                CREATE TABLE IF NOT EXISTS governance_events (
                    event_id TEXT PRIMARY KEY,
                    aggregate_type TEXT NOT NULL,
                    aggregate_id TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    occurred_at TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS governance_capacity_limits (
                    scope_type TEXT NOT NULL CHECK(scope_type IN ('GLOBAL','PROJECT')),
                    scope_id TEXT NOT NULL,
                    max_concurrency INTEGER NOT NULL CHECK(max_concurrency > 0),
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY(scope_type,scope_id),
                    CHECK((scope_type='GLOBAL' AND scope_id='global') OR
                          (scope_type='PROJECT' AND length(scope_id)>0))
                );
                CREATE TRIGGER IF NOT EXISTS governance_events_no_update
                    BEFORE UPDATE ON governance_events
                    BEGIN SELECT RAISE(ABORT, 'governance evidence is append-only'); END;
                CREATE TRIGGER IF NOT EXISTS governance_events_no_delete
                    BEFORE DELETE ON governance_events
                    BEGIN SELECT RAISE(ABORT, 'governance evidence is append-only'); END;
            """)
            conn.execute(
                "INSERT OR IGNORE INTO governance_meta(key,value) VALUES('schema_version',?)",
                (str(self.SCHEMA_VERSION),),
            )
            version = int(conn.execute(
                "SELECT value FROM governance_meta WHERE key='schema_version'"
            ).fetchone()["value"])
            if version not in {1, 2, 3, self.SCHEMA_VERSION}:
                raise RuntimeError(
                    f"Unsupported governance schema {version}; expected 1 or {self.SCHEMA_VERSION}"
                )
            if version < 3:
                columns = {
                    row["name"] for row in conn.execute(
                        "PRAGMA table_info(dispatch_intents)"
                    ).fetchall()
                }
                for name, declaration in (
                    ("runtime_name", "TEXT"),
                    ("runtime_execution_id", "TEXT"),
                    ("reconciliation_evidence_digest", "TEXT"),
                ):
                    if name not in columns:
                        conn.execute(
                            f"ALTER TABLE dispatch_intents ADD COLUMN {name} {declaration}"
                        )
                version = 3
            if version < 4:
                columns = {
                    row["name"] for row in conn.execute(
                        "PRAGMA table_info(execution_authorizations)"
                    ).fetchall()
                }
                if "approved_by" not in columns:
                    conn.execute(
                        "ALTER TABLE execution_authorizations ADD COLUMN approved_by TEXT"
                    )
                    conn.execute(
                        "UPDATE execution_authorizations SET approved_by=principal_id"
                    )
                conn.execute(
                    "UPDATE governance_meta SET value=? WHERE key='schema_version'",
                    (str(self.SCHEMA_VERSION),),
                )

    @staticmethod
    def _event(conn: sqlite3.Connection, aggregate_type: str,
               aggregate_id: str, event_type: str, payload: dict[str, Any]) -> None:
        conn.execute(
            """INSERT INTO governance_events VALUES(?,?,?,?,?,?)""",
            (new_id("gev"), aggregate_type, aggregate_id, event_type, utc_now(),
             json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)),
        )

    @staticmethod
    def _authorization(row: sqlite3.Row) -> ExecutionAuthorization:
        return ExecutionAuthorization(
            row["authorization_id"], row["project_id"], row["plan_id"],
            row["task_id"], row["principal_id"], row["decision"],
            row["policy_version"], row["approved_by"] or row["principal_id"],
            json.loads(row["limits_json"]),
            row["request_digest"], row["decided_at"], row["expires_at"],
            row["revoked_at"], row["revocation_reason"],
        )

    @staticmethod
    def _intent(row: sqlite3.Row) -> DispatchIntent:
        return DispatchIntent(
            row["intent_id"], row["authorization_id"], row["project_id"],
            row["plan_id"], row["task_id"], row["idempotency_key"],
            row["request_digest"], row["state"], row["claim_owner"],
            row["claim_expires_at"], row["fencing_token"],
            row["attempt_number"], row["created_at"], row["updated_at"],
            row["runtime_name"], row["runtime_execution_id"],
        )

    @classmethod
    def _validate_limits(cls, limits: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(limits, dict):
            raise ValidationError("limits must be an object")
        unknown = set(limits) - cls.ALLOWED_LIMITS
        if unknown:
            raise ValidationError("Unknown execution limits: " + ", ".join(sorted(unknown)))
        normalized = dict(limits)
        for key in ("max_concurrency", "max_task_count", "max_wall_seconds",
                    "max_tokens", "max_cost_microunits"):
            if key in normalized and (
                isinstance(normalized[key], bool) or not isinstance(normalized[key], int)
                or normalized[key] <= 0
            ):
                raise ValidationError(f"{key} must be a positive integer")
        if "deadline_at" in normalized:
            _timestamp(normalized["deadline_at"])
        if "allowed_actions" in normalized:
            actions = normalized["allowed_actions"]
            if not isinstance(actions, list) or not actions or any(
                not isinstance(item, str) or not item.strip() for item in actions
            ):
                raise ValidationError("allowed_actions must be a non-empty string array")
            normalized["allowed_actions"] = sorted(set(actions))
        if "allowed_motor_ids" in normalized:
            motors = normalized["allowed_motor_ids"]
            if not isinstance(motors, list) or not motors or any(
                not isinstance(item, str) or not item.strip() for item in motors
            ):
                raise ValidationError("allowed_motor_ids must be a non-empty string array")
            normalized["allowed_motor_ids"] = sorted(set(item.strip() for item in motors))
        return normalized

    def authorize(
        self, *, project_id: str, plan_id: str, task_id: str,
        principal_id: str, decision: str, policy_version: str,
        limits: dict[str, Any], expires_at: str, request_digest: str,
        approved_by: str | None = None,
    ) -> ExecutionAuthorization:
        if decision not in {"ALLOW", "DENY", "REQUIRES_APPROVAL"}:
            raise ValidationError("Invalid authorization decision")
        if not principal_id.strip() or not policy_version.strip() or not request_digest.strip():
            raise ValidationError("principal_id, policy_version and request_digest are required")
        if approved_by is not None and (not isinstance(approved_by, str) or not approved_by.strip()):
            raise ValidationError("approved_by must be a non-empty string when provided")
        normalized_limits = self._validate_limits(limits)
        expiry = _timestamp(expires_at)
        now = _now()
        if expiry <= now:
            raise ValidationError("Authorization expiry must be in the future")
        authorization = ExecutionAuthorization(
            new_id("auth"), project_id, plan_id, task_id, principal_id, decision,
            policy_version, approved_by or principal_id, normalized_limits,
            request_digest, utc_now(), expiry.isoformat(timespec="microseconds"),
            None, None,
        )
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            plan = conn.execute(
                "SELECT project_id,status FROM plan_revisions WHERE plan_id=?", (plan_id,)
            ).fetchone()
            if plan is None or plan["project_id"] != project_id:
                raise NotFoundError("Plan revision not found in project")
            if plan["status"] != "PUBLISHED":
                raise AuthorizationError("Execution requires a published plan revision")
            membership = conn.execute(
                "SELECT 1 FROM plan_tasks WHERE plan_id=? AND task_id=?",
                (plan_id, task_id),
            ).fetchone()
            if membership is None:
                raise AuthorizationError("Task is not part of the requested plan revision")
            task = conn.execute(
                "SELECT project_id FROM tasks WHERE task_id=?", (task_id,)
            ).fetchone()
            if task is None or task["project_id"] != project_id:
                raise AuthorizationError("Task does not belong to the project")
            conn.execute(
                """INSERT INTO execution_authorizations(
                    authorization_id,project_id,plan_id,task_id,principal_id,
                    decision,policy_version,approved_by,limits_json,request_digest,decided_at,
                    expires_at,revoked_at,revocation_reason
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (authorization.authorization_id, project_id, plan_id, task_id,
                 principal_id, decision, policy_version, authorization.approved_by,
                 json.dumps(normalized_limits, sort_keys=True, separators=(",", ":")),
                 request_digest, authorization.decided_at, authorization.expires_at,
                 None, None),
            )
            self._event(conn, "authorization", authorization.authorization_id,
                        "execution.authorization_decided", {
                            "project_id": project_id, "plan_id": plan_id,
                            "task_id": task_id, "principal_id": principal_id,
                            "approved_by": approved_by or principal_id,
                            "decision": decision, "policy_version": policy_version,
                            "request_digest": request_digest,
                        })
            conn.commit()
        return authorization

    def revoke(self, authorization_id: str, *, reason: str) -> ExecutionAuthorization:
        if not reason or not reason.strip():
            raise ValidationError("Revocation reason is required")
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM execution_authorizations WHERE authorization_id=?",
                (authorization_id,),
            ).fetchone()
            if row is None:
                raise NotFoundError(f"Authorization not found: {authorization_id}")
            if row["revoked_at"] is None:
                revoked_at = utc_now()
                conn.execute(
                    """UPDATE execution_authorizations
                       SET revoked_at=?,revocation_reason=? WHERE authorization_id=?""",
                    (revoked_at, reason.strip(), authorization_id),
                )
                self._event(conn, "authorization", authorization_id,
                            "execution.authorization_revoked", {"reason": reason.strip()})
                row = conn.execute(
                    "SELECT * FROM execution_authorizations WHERE authorization_id=?",
                    (authorization_id,),
                ).fetchone()
            conn.commit()
        return self._authorization(row)

    def get_authorization(self, authorization_id: str) -> ExecutionAuthorization:
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT * FROM execution_authorizations WHERE authorization_id=?",
                (authorization_id,),
            ).fetchone()
        if row is None:
            raise NotFoundError(f"Authorization not found: {authorization_id}")
        return self._authorization(row)

    def find_authorization(
        self, *, project_id: str, plan_id: str, task_id: str,
        principal_id: str, request_digest: str,
    ) -> ExecutionAuthorization:
        """Find the unique active ALLOW authorization for one exact request digest.

        This is a read-only lookup: it never creates, upgrades or renews an
        authorization. Ambiguous matches fail closed.
        """
        for name, value in (
            ("project_id", project_id), ("plan_id", plan_id),
            ("task_id", task_id), ("principal_id", principal_id),
            ("request_digest", request_digest),
        ):
            if not isinstance(value, str) or not value.strip():
                raise ValidationError(f"{name} must be a non-empty string")
        with closing(self._connect()) as conn:
            rows = conn.execute(
                """SELECT * FROM execution_authorizations
                   WHERE project_id=? AND plan_id=? AND task_id=?
                     AND principal_id=? AND request_digest=?
                     AND decision='ALLOW' AND revoked_at IS NULL
                     AND expires_at>?
                   ORDER BY decided_at, authorization_id""",
                (project_id, plan_id, task_id, principal_id, request_digest, utc_now()),
            ).fetchall()
        if not rows:
            raise AuthorizationError("No active SCC preauthorization matches this exact request")
        if len(rows) != 1:
            raise ConflictError("Multiple active SCC authorizations match this exact request")
        return self._authorization(rows[0])

    def create_intent(
        self, authorization_id: str, *, idempotency_key: str, request_digest: str,
        authorization_request_digest: str | None = None,
    ) -> tuple[DispatchIntent, bool]:
        if not isinstance(idempotency_key, str) or not idempotency_key.strip():
            raise ValidationError("idempotency_key is required")
        if not isinstance(request_digest, str) or not request_digest.strip():
            raise ValidationError("request_digest is required")
        approved_digest = authorization_request_digest or request_digest
        if not isinstance(approved_digest, str) or not approved_digest.strip():
            raise ValidationError("authorization_request_digest is required")
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            auth = conn.execute(
                "SELECT * FROM execution_authorizations WHERE authorization_id=?",
                (authorization_id,),
            ).fetchone()
            if auth is None:
                raise NotFoundError(f"Authorization not found: {authorization_id}")
            if auth["decision"] != "ALLOW":
                raise AuthorizationError("Authorization decision does not allow execution")
            if auth["revoked_at"] is not None:
                raise AuthorizationError("Authorization has been revoked")
            if _timestamp(auth["expires_at"]) <= _now():
                raise AuthorizationError("Authorization has expired")
            existing = conn.execute(
                "SELECT * FROM dispatch_intents WHERE project_id=? AND idempotency_key=?",
                (auth["project_id"], idempotency_key),
            ).fetchone()
            if existing is not None:
                if existing["request_digest"] != request_digest:
                    raise ConflictError("Idempotency key reused with a different request")
                conn.commit()
                return self._intent(existing), False
            if auth["request_digest"] != approved_digest:
                raise AuthorizationError(
                    "Approved request digest does not match the authorization"
                )
            intent_id, now = new_id("int"), utc_now()
            conn.execute(
                """INSERT INTO dispatch_intents(
                    intent_id,authorization_id,project_id,plan_id,task_id,
                    idempotency_key,request_digest,state,claim_owner,claim_expires_at,
                    fencing_token,attempt_number,created_at,updated_at
                ) VALUES(?,?,?,?,?,?,?,'PREPARED',NULL,NULL,0,0,?,?)""",
                (intent_id, authorization_id, auth["project_id"], auth["plan_id"],
                 auth["task_id"], idempotency_key, request_digest, now, now),
            )
            self._event(conn, "dispatch_intent", intent_id,
                        "execution.dispatch_intent_prepared", {
                            "authorization_id": authorization_id,
                            "task_id": auth["task_id"],
                            "request_digest": request_digest,
                            "authorization_request_digest": approved_digest,
                        })
            row = conn.execute(
                "SELECT * FROM dispatch_intents WHERE intent_id=?", (intent_id,)
            ).fetchone()
            conn.commit()
            return self._intent(row), True

    def set_capacity_limit(
        self, *, max_concurrency: int, project_id: str | None = None,
    ) -> None:
        """Set a durable global or per-project active-execution ceiling.

        A missing row means no additional ceiling at that scope. The
        authorization's own max_concurrency remains an independent ceiling.
        """
        if isinstance(max_concurrency, bool) or not isinstance(max_concurrency, int) or max_concurrency < 1:
            raise ValidationError("max_concurrency must be a positive integer")
        scope_type = "GLOBAL" if project_id is None else "PROJECT"
        scope_id = "global" if project_id is None else project_id.strip()
        if not scope_id:
            raise ValidationError("project_id is required")
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            if project_id is not None:
                exists = conn.execute(
                    "SELECT 1 FROM projects WHERE project_id=?", (project_id,)
                ).fetchone()
                if exists is None:
                    raise NotFoundError(f"Project not found: {project_id}")
            conn.execute(
                """INSERT INTO governance_capacity_limits(
                    scope_type,scope_id,max_concurrency,updated_at
                ) VALUES(?,?,?,?)
                ON CONFLICT(scope_type,scope_id) DO UPDATE SET
                    max_concurrency=excluded.max_concurrency,
                    updated_at=excluded.updated_at""",
                (scope_type, scope_id, max_concurrency, utc_now()),
            )
            self._event(conn, "capacity_limit", f"{scope_type}:{scope_id}",
                        "execution.capacity_limit_set", {
                            "scope_type": scope_type, "scope_id": scope_id,
                            "max_concurrency": max_concurrency,
                        })
            conn.commit()

    @staticmethod
    def _active_count(
        conn: sqlite3.Connection, *, now_text: str,
        project_id: str | None = None, authorization_id: str | None = None,
    ) -> int:
        clauses = [
            """(i.state IN ('SUBMISSION_STARTED','SUBMITTED','RECONCILING','UNKNOWN')
                OR (i.state='CLAIMED' AND i.claim_expires_at>?))"""
        ]
        params: list[Any] = [now_text]
        if project_id is not None:
            clauses.append("i.project_id=?")
            params.append(project_id)
        if authorization_id is not None:
            clauses.append("i.authorization_id=?")
            params.append(authorization_id)
        return int(conn.execute(
            "SELECT COUNT(*) FROM dispatch_intents i WHERE " + " AND ".join(clauses),
            tuple(params),
        ).fetchone()[0])

    def claim_intent(
        self, intent_id: str, *, worker_id: str, lease_seconds: int = 60,
    ) -> DispatchIntent:
        if not worker_id or not worker_id.strip():
            raise ValidationError("worker_id is required")
        if isinstance(lease_seconds, bool) or not isinstance(lease_seconds, int) or not 1 <= lease_seconds <= 3600:
            raise ValidationError("lease_seconds must be between 1 and 3600")
        now = _now()
        now_text = now.isoformat(timespec="microseconds")
        lease_until = (now + timedelta(seconds=lease_seconds)).isoformat(timespec="microseconds")
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                """SELECT i.*,a.decision,a.expires_at,a.revoked_at,a.limits_json
                   FROM dispatch_intents i JOIN execution_authorizations a
                   ON a.authorization_id=i.authorization_id WHERE i.intent_id=?""",
                (intent_id,),
            ).fetchone()
            if row is None:
                raise NotFoundError(f"Dispatch intent not found: {intent_id}")
            if row["decision"] != "ALLOW" or row["revoked_at"] is not None:
                raise AuthorizationError("Execution authorization is not active")
            if _timestamp(row["expires_at"]) <= now:
                raise AuthorizationError("Execution authorization has expired")
            limits = json.loads(row["limits_json"])
            if "deadline_at" in limits and _timestamp(limits["deadline_at"]) <= now:
                raise AuthorizationError("Execution deadline has expired")
            if row["state"] == "CLAIMED" and row["claim_expires_at"] and _timestamp(row["claim_expires_at"]) > now:
                raise ConflictError("Dispatch intent already has an active claim")
            if row["state"] not in {"PREPARED", "CLAIMED"}:
                raise ConflictError("Dispatch intent is not claimable in its current state")

            # All capacity checks and the claim update run under BEGIN IMMEDIATE.
            # Active UNKNOWN work retains its slot until explicit reconciliation.
            active_project = self._active_count(
                conn, now_text=now_text, project_id=row["project_id"]
            )
            active_authorization = self._active_count(
                conn, now_text=now_text, authorization_id=row["authorization_id"]
            )
            project_limit = conn.execute(
                """SELECT max_concurrency FROM governance_capacity_limits
                   WHERE scope_type='PROJECT' AND scope_id=?""",
                (row["project_id"],),
            ).fetchone()
            global_limit = conn.execute(
                """SELECT max_concurrency FROM governance_capacity_limits
                   WHERE scope_type='GLOBAL' AND scope_id='global'"""
            ).fetchone()
            if "max_concurrency" in limits and active_authorization >= limits["max_concurrency"]:
                raise ConflictError("Authorization concurrency limit reached")
            if project_limit is not None and active_project >= project_limit["max_concurrency"]:
                raise ConflictError("Project concurrency limit reached")
            active_global = self._active_count(conn, now_text=now_text)
            if global_limit is not None and active_global >= global_limit["max_concurrency"]:
                raise ConflictError("Global concurrency limit reached")

            token = row["fencing_token"] + 1
            conn.execute(
                """UPDATE dispatch_intents SET state='CLAIMED',claim_owner=?,
                   claim_expires_at=?,fencing_token=?,attempt_number=attempt_number+1,
                   updated_at=? WHERE intent_id=?""",
                (worker_id.strip(), lease_until, token, now_text, intent_id),
            )
            self._event(conn, "dispatch_intent", intent_id, "execution.intent_claimed", {
                "worker_id": worker_id.strip(), "fencing_token": token,
                "claim_expires_at": lease_until,
            })
            updated = conn.execute(
                "SELECT * FROM dispatch_intents WHERE intent_id=?", (intent_id,)
            ).fetchone()
            conn.commit()
        return self._intent(updated)

    def mark_submission_started(
        self, intent_id: str, *, worker_id: str, fencing_token: int,
    ) -> DispatchIntent:
        """Atomically validate the live lease and authorization before external I/O.

        The caller must invoke this immediately before contacting the runtime.
        A successful transition is a one-way safety boundary: after it, an
        uncertain outcome must be reconciled, never blindly resubmitted.
        """
        if not worker_id or not worker_id.strip():
            raise ValidationError("worker_id is required")
        if isinstance(fencing_token, bool) or not isinstance(fencing_token, int) or fencing_token < 1:
            raise ValidationError("fencing_token must be a positive integer")
        now = _now()
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                """SELECT i.*,a.decision,a.expires_at,a.revoked_at,a.limits_json
                   FROM dispatch_intents i JOIN execution_authorizations a
                   ON a.authorization_id=i.authorization_id WHERE i.intent_id=?""",
                (intent_id,),
            ).fetchone()
            if row is None:
                raise NotFoundError(f"Dispatch intent not found: {intent_id}")
            if row["state"] != "CLAIMED":
                raise ConflictError("Only a claimed intent can start submission")
            if row["claim_owner"] != worker_id.strip() or row["fencing_token"] != fencing_token:
                raise ConflictError("Worker claim is stale or owned by another worker")
            if not row["claim_expires_at"] or _timestamp(row["claim_expires_at"]) <= now:
                raise ConflictError("Worker claim lease has expired")
            if row["decision"] != "ALLOW" or row["revoked_at"] is not None:
                raise AuthorizationError("Execution authorization is not active")
            if _timestamp(row["expires_at"]) <= now:
                raise AuthorizationError("Execution authorization has expired")
            limits = json.loads(row["limits_json"])
            if "deadline_at" in limits and _timestamp(limits["deadline_at"]) <= now:
                raise AuthorizationError("Execution deadline has expired")

            # Budget ceilings are enforced at the same transaction boundary
            # as submission authorization. Missing ledger state fails closed.
            budget_dimensions = {
                "max_tokens": "reserved_tokens",
                "max_cost_microunits": "reserved_cost_microunits",
            }
            required_dimensions = [
                column for limit, column in budget_dimensions.items()
                if limit in limits
            ]
            if required_dimensions:
                ledger_exists = conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='budget_reservations'"
                ).fetchone()
                if ledger_exists is None:
                    raise ConflictError("Budget ledger is not initialized")
                reservation = conn.execute(
                    """SELECT state,reserved_tokens,reserved_cost_microunits
                       FROM budget_reservations
                       WHERE intent_id=? AND authorization_id=?""",
                    (intent_id, row["authorization_id"]),
                ).fetchone()
                if reservation is None or reservation["state"] != "RESERVED":
                    raise ConflictError("Active budget reservation is required before submission")
                if any(reservation[column] is None for column in required_dimensions):
                    raise ConflictError("Budget reservation does not cover every authorized budget dimension")

            now_text = now.isoformat(timespec="microseconds")
            conn.execute(
                """UPDATE dispatch_intents SET state='SUBMISSION_STARTED',
                   updated_at=? WHERE intent_id=?""",
                (now_text, intent_id),
            )
            self._event(conn, "dispatch_intent", intent_id,
                        "execution.submission_started", {
                            "worker_id": worker_id.strip(),
                            "fencing_token": fencing_token,
                        })
            updated = conn.execute(
                "SELECT * FROM dispatch_intents WHERE intent_id=?", (intent_id,)
            ).fetchone()
            conn.commit()
        return self._intent(updated)

    def claim_submission_recovery(
        self, intent_id: str, *, worker_id: str, lease_seconds: int = 60,
    ) -> DispatchIntent:
        """Claim an ambiguous submission for an exact operation-idempotent retry.

        This path is only valid before a Cayu task identity has been persisted.
        Cayu's durable operation receipt makes repeating the same operation_id
        and byte-equivalent request safe; it is not a general task retry.
        """
        if not isinstance(worker_id, str) or not worker_id.strip():
            raise ValidationError("worker_id is required")
        if isinstance(lease_seconds, bool) or not isinstance(lease_seconds, int) or not 1 <= lease_seconds <= 3600:
            raise ValidationError("lease_seconds must be between 1 and 3600")
        now = _now()
        now_text = now.isoformat(timespec="microseconds")
        lease_until = (now + timedelta(seconds=lease_seconds)).isoformat(timespec="microseconds")
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                """SELECT i.*,a.decision,a.expires_at,a.revoked_at,a.limits_json
                   FROM dispatch_intents i JOIN execution_authorizations a
                   ON a.authorization_id=i.authorization_id WHERE i.intent_id=?""",
                (intent_id,),
            ).fetchone()
            if row is None:
                raise NotFoundError(f"Dispatch intent not found: {intent_id}")
            if row["runtime_execution_id"] is not None or row["runtime_name"] is not None:
                raise ConflictError("An external runtime identity already exists; reconcile, do not resubmit")
            if row["state"] not in {"UNKNOWN", "SUBMISSION_STARTED"}:
                raise ConflictError("Intent is not an ambiguous submission")
            if row["state"] == "SUBMISSION_STARTED" and row["claim_expires_at"] and _timestamp(row["claim_expires_at"]) > now:
                raise ConflictError("The original submission lease is still active")
            if row["decision"] != "ALLOW" or row["revoked_at"] is not None:
                raise AuthorizationError("Original execution authorization is not active")
            if _timestamp(row["expires_at"]) <= now:
                raise AuthorizationError("Original execution authorization has expired")
            limits = json.loads(row["limits_json"])
            if "deadline_at" in limits and _timestamp(limits["deadline_at"]) <= now:
                raise AuthorizationError("Original execution deadline has expired")
            token = row["fencing_token"] + 1
            conn.execute(
                """UPDATE dispatch_intents SET state='CLAIMED',claim_owner=?,
                   claim_expires_at=?,fencing_token=?,updated_at=? WHERE intent_id=?""",
                (worker_id.strip(), lease_until, token, now_text, intent_id),
            )
            self._event(conn, "dispatch_intent", intent_id,
                        "execution.ambiguous_submission_recovery_claimed", {
                            "worker_id": worker_id.strip(),
                            "fencing_token": token,
                            "claim_expires_at": lease_until,
                        })
            updated = conn.execute(
                "SELECT * FROM dispatch_intents WHERE intent_id=?", (intent_id,)
            ).fetchone()
            conn.commit()
        return self._intent(updated)

    def mark_submission_unknown(self, intent_id: str, *, worker_id: str, fencing_token: int) -> DispatchIntent:
        """Release a failed submission claim while retaining the exact retry identity."""
        if not isinstance(worker_id, str) or not worker_id.strip():
            raise ValidationError("worker_id is required")
        if isinstance(fencing_token, bool) or not isinstance(fencing_token, int) or fencing_token < 1:
            raise ValidationError("fencing_token must be a positive integer")
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM dispatch_intents WHERE intent_id=?", (intent_id,)
            ).fetchone()
            if row is None:
                raise NotFoundError(f"Dispatch intent not found: {intent_id}")
            if row["state"] != "SUBMISSION_STARTED":
                raise ConflictError("Only a started submission can become UNKNOWN")
            if row["claim_owner"] != worker_id.strip() or row["fencing_token"] != fencing_token:
                raise ConflictError("Submission recovery claim is stale or owned by another worker")
            if row["runtime_execution_id"] is not None:
                raise ConflictError("Runtime identity exists; submission cannot be marked identity-unknown")
            now_text = utc_now()
            conn.execute(
                """UPDATE dispatch_intents SET state='UNKNOWN',claim_owner=NULL,
                   claim_expires_at=NULL,updated_at=? WHERE intent_id=?""",
                (now_text, intent_id),
            )
            self._event(conn, "dispatch_intent", intent_id,
                        "execution.submission_outcome_unknown", {
                            "worker_id": worker_id.strip(),
                            "fencing_token": fencing_token,
                            "retry_identity_retained": True,
                        })
            updated = conn.execute(
                "SELECT * FROM dispatch_intents WHERE intent_id=?", (intent_id,)
            ).fetchone()
            conn.commit()
        return self._intent(updated)

    def mark_submitted_succeeded(
        self, intent_id: str, *, worker_id: str, terminal_status: str,
        evidence_digest: str,
    ) -> DispatchIntent:
        """Close a SUBMITTED execution whose runtime outcome is terminal.

        The runtime_execution_id must already be persisted (record_runtime_submission
        must have been called). terminal_status must be SUCCEEDED, FAILED or CANCELLED.
        evidence_digest must be a lowercase sha256 digest. The caller must be the
        current claim_owner (the dispatcher that submitted the task).
        """
        if not isinstance(worker_id, str) or not worker_id.strip():
            raise ValidationError("worker_id is required")
        if terminal_status not in {"SUCCEEDED", "FAILED", "CANCELLED"}:
            raise ValidationError(
                "terminal_status must be SUCCEEDED, FAILED or CANCELLED"
            )
        if not isinstance(evidence_digest, str) or not re.fullmatch(
            r"sha256:[0-9a-f]{64}", evidence_digest
        ):
            raise ValidationError(
                "evidence_digest must be a lowercase sha256 digest"
            )
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM dispatch_intents WHERE intent_id=?",
                (intent_id,),
            ).fetchone()
            if row is None:
                raise NotFoundError(f"Dispatch intent not found: {intent_id}")
            if row["state"] != "SUBMITTED":
                raise ConflictError(
                    "Only SUBMITTED executions can be closed via mark_submitted_succeeded"
                )
            if row["claim_owner"] != worker_id.strip():
                raise ConflictError(
                    "worker_id does not match the current claim owner"
                )
            if not row["runtime_execution_id"]:
                raise ConflictError(
                    "Cannot close execution without a persisted runtime_execution_id"
                )
            now_text = utc_now()
            conn.execute(
                """UPDATE dispatch_intents SET state=?,updated_at=?
                   WHERE intent_id=?""",
                (terminal_status, now_text, intent_id),
            )
            self._event(
                conn, "dispatch_intent", intent_id,
                "execution.submitted_closed",
                {
                    "worker_id": worker_id.strip(),
                    "terminal_status": terminal_status,
                    "evidence_digest": evidence_digest,
                    "runtime_execution_id": row["runtime_execution_id"],
                },
            )
            updated = conn.execute(
                "SELECT * FROM dispatch_intents WHERE intent_id=?",
                (intent_id,),
            ).fetchone()
            conn.commit()
        return self._intent(updated)

    def record_runtime_submission(
        self, intent_id: str, *, runtime_name: str,
        runtime_execution_id: str, status: str,
    ) -> DispatchIntent:
        """Persist the external identity returned by a successful runtime submit."""
        if not isinstance(runtime_name, str) or not runtime_name.strip():
            raise ValidationError("runtime_name is required")
        if not isinstance(runtime_execution_id, str) or not runtime_execution_id.strip():
            raise ValidationError("runtime_execution_id is required")
        normalized = status.strip().upper() if isinstance(status, str) else ""
        allowed = {"QUEUED": "SUBMITTED", "RUNNING": "SUBMITTED",
                   "SUCCEEDED": "SUCCEEDED", "FAILED": "FAILED",
                   "CANCELLED": "CANCELLED", "UNKNOWN": "UNKNOWN"}
        if normalized not in allowed:
            raise ValidationError("Unsupported normalized runtime status")
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM dispatch_intents WHERE intent_id=?", (intent_id,)
            ).fetchone()
            if row is None:
                raise NotFoundError(f"Dispatch intent not found: {intent_id}")
            if row["state"] != "SUBMISSION_STARTED":
                if (row["runtime_name"] == runtime_name and
                    row["runtime_execution_id"] == runtime_execution_id and
                    row["state"] == allowed[normalized]):
                    conn.commit()
                    return self._intent(row)
                raise ConflictError("Runtime submission can only be recorded once")
            now_text = _now().isoformat(timespec="microseconds")
            target = allowed[normalized]
            conn.execute(
                """UPDATE dispatch_intents SET runtime_name=?,runtime_execution_id=?,
                   state=?,updated_at=? WHERE intent_id=?""",
                (runtime_name.strip(), runtime_execution_id.strip(), target,
                 now_text, intent_id),
            )
            self._event(conn, "dispatch_intent", intent_id,
                        "execution.runtime_submission_recorded", {
                            "runtime_name": runtime_name.strip(),
                            "runtime_execution_id": runtime_execution_id.strip(),
                            "normalized_status": normalized,
                        })
            updated = conn.execute(
                "SELECT * FROM dispatch_intents WHERE intent_id=?", (intent_id,)
            ).fetchone()
            conn.commit()
        return self._intent(updated)

    def claim_reconciliation(
        self, intent_id: str, *, worker_id: str, lease_seconds: int = 60,
    ) -> DispatchIntent:
        if not worker_id or not worker_id.strip():
            raise ValidationError("worker_id is required")
        if isinstance(lease_seconds, bool) or not isinstance(lease_seconds, int) or not 1 <= lease_seconds <= 3600:
            raise ValidationError("lease_seconds must be between 1 and 3600")
        now = _now()
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM dispatch_intents WHERE intent_id=?", (intent_id,)
            ).fetchone()
            if row is None:
                raise NotFoundError(f"Dispatch intent not found: {intent_id}")
            if row["state"] not in {"SUBMITTED", "UNKNOWN", "RECONCILING"}:
                raise ConflictError("Only SUBMITTED, UNKNOWN or expired RECONCILING executions can be claimed")
            if not row["runtime_name"] or not row["runtime_execution_id"]:
                raise ConflictError("External runtime identity is required for reconciliation")
            if (row["state"] == "RECONCILING" and row["claim_expires_at"]
                    and _timestamp(row["claim_expires_at"]) > now):
                raise ConflictError("Reconciliation is already claimed")
            token = row["fencing_token"] + 1
            lease_until = (now + timedelta(seconds=lease_seconds)).isoformat(timespec="microseconds")
            now_text = now.isoformat(timespec="microseconds")
            conn.execute(
                """UPDATE dispatch_intents SET state='RECONCILING',claim_owner=?,
                   claim_expires_at=?,fencing_token=?,updated_at=? WHERE intent_id=?""",
                (worker_id.strip(), lease_until, token, now_text, intent_id),
            )
            self._event(conn, "dispatch_intent", intent_id,
                        "execution.reconciliation_claimed", {
                            "worker_id": worker_id.strip(), "fencing_token": token,
                            "runtime_name": row["runtime_name"],
                            "runtime_execution_id": row["runtime_execution_id"],
                        })
            updated = conn.execute(
                "SELECT * FROM dispatch_intents WHERE intent_id=?", (intent_id,)
            ).fetchone()
            conn.commit()
        return self._intent(updated)

    def renew_reconciliation_claim(
        self, intent_id: str, *, worker_id: str, fencing_token: int,
        lease_seconds: int = 60,
    ) -> DispatchIntent:
        """Extend a live reconciliation lease without changing its fencing token."""
        if not isinstance(worker_id, str) or not worker_id.strip():
            raise ValidationError("worker_id is required")
        if isinstance(fencing_token, bool) or not isinstance(fencing_token, int) or fencing_token < 1:
            raise ValidationError("fencing_token must be a positive integer")
        if isinstance(lease_seconds, bool) or not isinstance(lease_seconds, int) or not 1 <= lease_seconds <= 3600:
            raise ValidationError("lease_seconds must be between 1 and 3600")
        now = _now()
        now_text = now.isoformat(timespec="microseconds")
        lease_until = (now + timedelta(seconds=lease_seconds)).isoformat(timespec="microseconds")
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM dispatch_intents WHERE intent_id=?", (intent_id,)
            ).fetchone()
            if row is None:
                raise NotFoundError(f"Dispatch intent not found: {intent_id}")
            if row["state"] != "RECONCILING":
                raise ConflictError("Intent is not claimed for reconciliation")
            if row["claim_owner"] != worker_id.strip() or row["fencing_token"] != fencing_token:
                raise ConflictError("Reconciliation claim is stale or owned by another worker")
            if not row["claim_expires_at"] or _timestamp(row["claim_expires_at"]) <= now:
                raise ConflictError("Expired reconciliation lease cannot be renewed")
            conn.execute(
                """UPDATE dispatch_intents SET claim_expires_at=?,updated_at=?
                   WHERE intent_id=?""",
                (lease_until, now_text, intent_id),
            )
            self._event(conn, "dispatch_intent", intent_id,
                        "execution.reconciliation_lease_renewed", {
                            "worker_id": worker_id.strip(),
                            "fencing_token": fencing_token,
                            "claim_expires_at": lease_until,
                        })
            updated = conn.execute(
                "SELECT * FROM dispatch_intents WHERE intent_id=?", (intent_id,)
            ).fetchone()
            conn.commit()
        return self._intent(updated)

    def complete_reconciliation(
        self, intent_id: str, *, worker_id: str, fencing_token: int,
        terminal_status: str, evidence_digest: str,
    ) -> DispatchIntent:
        if not worker_id or not worker_id.strip():
            raise ValidationError("worker_id is required")
        if isinstance(fencing_token, bool) or not isinstance(fencing_token, int) or fencing_token < 1:
            raise ValidationError("fencing_token must be a positive integer")
        terminal = terminal_status.strip().upper() if isinstance(terminal_status, str) else ""
        if terminal not in {"SUCCEEDED", "FAILED", "CANCELLED"}:
            raise ValidationError("Reconciliation requires a confirmed terminal status")
        if not isinstance(evidence_digest, str) or not evidence_digest.strip():
            raise ValidationError("evidence_digest is required")
        now = _now()
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM dispatch_intents WHERE intent_id=?", (intent_id,)
            ).fetchone()
            if row is None:
                raise NotFoundError(f"Dispatch intent not found: {intent_id}")
            if row["state"] != "RECONCILING":
                raise ConflictError("Intent is not claimed for reconciliation")
            if row["claim_owner"] != worker_id.strip() or row["fencing_token"] != fencing_token:
                raise ConflictError("Reconciliation claim is stale or owned by another worker")
            if not row["claim_expires_at"] or _timestamp(row["claim_expires_at"]) <= now:
                raise ConflictError("Reconciliation lease has expired")
            now_text = now.isoformat(timespec="microseconds")
            conn.execute(
                """UPDATE dispatch_intents SET state=?,reconciliation_evidence_digest=?,
                   claim_owner=NULL,claim_expires_at=NULL,updated_at=? WHERE intent_id=?""",
                (terminal, evidence_digest.strip(), now_text, intent_id),
            )
            self._event(conn, "dispatch_intent", intent_id,
                        "execution.reconciliation_completed", {
                            "terminal_status": terminal,
                            "evidence_digest": evidence_digest.strip(),
                            "runtime_name": row["runtime_name"],
                            "runtime_execution_id": row["runtime_execution_id"],
                            "worker_id": worker_id.strip(),
                            "fencing_token": fencing_token,
                        })
            updated = conn.execute(
                "SELECT * FROM dispatch_intents WHERE intent_id=?", (intent_id,)
            ).fetchone()
            conn.commit()
        return self._intent(updated)

    def list_recovery_candidate_ids(
        self, *, limit: int = 20, offset: int = 0,
    ) -> tuple[str, ...]:
        """List bounded dispatch intents requiring recovery attention.

        Includes nonterminal states and terminal intents whose budget hold is
        absent or not settled. This query is read-only and deterministic.
        """
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 500:
            raise ValidationError("limit must be between 1 and 500")
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            raise ValidationError("offset must be a non-negative integer")
        with closing(self._connect()) as conn:
            conn.execute("PRAGMA query_only=ON")
            rows = conn.execute(
                """SELECT d.intent_id
                   FROM dispatch_intents AS d
                   LEFT JOIN budget_reservations AS b ON b.intent_id=d.intent_id
                   WHERE d.state IN (
                       'SUBMISSION_STARTED','SUBMITTED','UNKNOWN','RECONCILING'
                   )
                   OR (
                       d.state IN ('SUCCEEDED','FAILED','CANCELLED')
                       AND (b.intent_id IS NULL OR b.state <> 'SETTLED')
                   )
                   ORDER BY d.updated_at ASC, d.intent_id ASC
                   LIMIT ? OFFSET ?""",
                (limit, offset),
            ).fetchall()
        return tuple(row["intent_id"] for row in rows)

    def get_intent(self, intent_id: str) -> DispatchIntent:
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT * FROM dispatch_intents WHERE intent_id=?", (intent_id,)
            ).fetchone()
        if row is None:
            raise NotFoundError(f"Dispatch intent not found: {intent_id}")
        return self._intent(row)
