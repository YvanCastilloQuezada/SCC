"""SCC-owned registry for execution motors and authenticated workloads.

This registry maps identities already verified by a trusted credential
verifier. It does not authenticate credentials and must never consume
motor_id values supplied by an HTTP request as identity evidence.
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from .errors import AuthorizationError, ConflictError, NotFoundError, ValidationError


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _required(value: str, field: str, limit: int) -> str:
    if (not isinstance(value, str) or not value.strip() or len(value.strip()) > limit
            or any(ord(char) < 32 or ord(char) == 127 for char in value)):
        raise ValidationError(f"{field} must contain 1..{limit} printable characters")
    return value.strip()


@dataclass(frozen=True, slots=True)
class MotorRecord:
    motor_id: str
    motor_type: str
    status: str
    created_at: str
    updated_at: str


@dataclass(frozen=True, slots=True)
class MotorBinding:
    binding_id: str
    issuer: str
    principal_id: str
    motor_id: str
    status: str
    created_by: str
    created_at: str
    revoked_by: str | None
    revoked_at: str | None
    revocation_reason: str | None


class MotorRegistry:
    """Persistent SCC authority for motor lifecycle and workload assignment."""

    def __init__(self, database: str | Path) -> None:
        self.database = str(database)
        if self.database == ":memory:":
            raise ValidationError("MotorRegistry requires the canonical file-backed SCC database")
        Path(self.database).expanduser().parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.database, timeout=10.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=10000")
        if self.database != ":memory:":
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=FULL")
        return conn

    def _initialize(self) -> None:
        with closing(self._connect()) as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS execution_motors (
                    motor_id TEXT PRIMARY KEY,
                    motor_type TEXT NOT NULL,
                    status TEXT NOT NULL CHECK(status IN ('ACTIVE','SUSPENDED','REVOKED')),
                    created_by TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    lifecycle_generation INTEGER NOT NULL DEFAULT 1 CHECK(lifecycle_generation >= 1)
                );
                CREATE TABLE IF NOT EXISTS motor_dispatch_permits (
                    permit_id TEXT PRIMARY KEY,
                    intent_id TEXT NOT NULL,
                    motor_id TEXT NOT NULL REFERENCES execution_motors(motor_id),
                    request_digest TEXT NOT NULL,
                    lifecycle_generation INTEGER NOT NULL,
                    status TEXT NOT NULL CHECK(status IN ('ISSUED','CONSUMED','INVALIDATED','EXPIRED')),
                    expires_at TEXT NOT NULL,
                    created_by TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    consumed_at TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_motor_dispatch_permits_motor_status
                    ON motor_dispatch_permits(motor_id,status);
                CREATE TABLE IF NOT EXISTS motor_workload_bindings (
                    binding_id TEXT PRIMARY KEY,
                    issuer TEXT NOT NULL,
                    principal_id TEXT NOT NULL,
                    motor_id TEXT NOT NULL REFERENCES execution_motors(motor_id),
                    status TEXT NOT NULL CHECK(status IN ('ACTIVE','REVOKED')),
                    created_by TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    revoked_by TEXT,
                    revoked_at TEXT,
                    revocation_reason TEXT,
                    CHECK((status='ACTIVE' AND revoked_at IS NULL AND revoked_by IS NULL)
                       OR (status='REVOKED' AND revoked_at IS NOT NULL AND revoked_by IS NOT NULL))
                );
                CREATE UNIQUE INDEX IF NOT EXISTS uq_active_workload_principal
                    ON motor_workload_bindings(issuer,principal_id) WHERE status='ACTIVE';
                CREATE INDEX IF NOT EXISTS idx_motor_bindings_motor
                    ON motor_workload_bindings(motor_id,status);
                CREATE TABLE IF NOT EXISTS motor_registry_events (
                    event_id TEXT PRIMARY KEY,
                    aggregate_type TEXT NOT NULL,
                    aggregate_id TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    occurred_at TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                );
                CREATE TRIGGER IF NOT EXISTS motor_registry_events_no_update
                    BEFORE UPDATE ON motor_registry_events
                    BEGIN SELECT RAISE(ABORT, 'motor registry events are append-only'); END;
                CREATE TRIGGER IF NOT EXISTS motor_registry_events_no_delete
                    BEFORE DELETE ON motor_registry_events
                    BEGIN SELECT RAISE(ABORT, 'motor registry events are append-only'); END;
            """)
            columns = {row["name"] for row in conn.execute("PRAGMA table_info(execution_motors)")}
            if "lifecycle_generation" not in columns:
                conn.execute("ALTER TABLE execution_motors ADD COLUMN lifecycle_generation INTEGER NOT NULL DEFAULT 1")

    @staticmethod
    def _event(conn: sqlite3.Connection, aggregate_type: str, aggregate_id: str,
               event_type: str, occurred_at: str, payload: dict) -> None:
        import uuid
        conn.execute(
            """INSERT INTO motor_registry_events
               (event_id,aggregate_type,aggregate_id,event_type,occurred_at,payload_json)
               VALUES(?,?,?,?,?,?)""",
            (f"mre_{uuid.uuid4().hex}", aggregate_type, aggregate_id,
             event_type, occurred_at,
             json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))),
        )

    @staticmethod
    def _motor(row: sqlite3.Row) -> MotorRecord:
        return MotorRecord(row["motor_id"], row["motor_type"], row["status"],
                           row["created_at"], row["updated_at"])

    @staticmethod
    def _binding(row: sqlite3.Row) -> MotorBinding:
        return MotorBinding(
            row["binding_id"], row["issuer"], row["principal_id"], row["motor_id"],
            row["status"], row["created_by"], row["created_at"], row["revoked_by"],
            row["revoked_at"], row["revocation_reason"],
        )

    def require_active_motor(self, motor_id: str) -> MotorRecord:
        """Resolve a dispatch target only when SCC has an active registered motor."""
        motor_id = _required(motor_id, "motor_id", 128)
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT * FROM execution_motors WHERE motor_id=?", (motor_id,)
            ).fetchone()
        if row is None:
            raise AuthorizationError("dispatch target motor is not registered")
        motor = self._motor(row)
        if motor.status != "ACTIVE":
            raise AuthorizationError("dispatch target motor is not active")
        return motor

    def issue_dispatch_permit(self, permit_id: str, intent_id: str, motor_id: str,
                             request_digest: str, *, expires_at: str,
                             created_by: str) -> dict:
        """Issue a generation-bound, single-use permit for the CAYU admission boundary.

        The caller must provide a stable permit_id for retry idempotency. CAYU must
        consume this permit immediately before accepting/creating the native task.
        """
        permit_id = _required(permit_id, "permit_id", 128)
        intent_id = _required(intent_id, "intent_id", 128)
        motor_id = _required(motor_id, "motor_id", 128)
        request_digest = _required(request_digest, "request_digest", 128)
        created_by = _required(created_by, "created_by", 513)
        expires_at = _required(expires_at, "expires_at", 64)
        try:
            expiry = datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
        except ValueError:
            raise ValidationError("expires_at must be an ISO-8601 timestamp") from None
        if expiry.tzinfo is None or expiry.astimezone(timezone.utc) <= datetime.now(timezone.utc):
            raise ValidationError("dispatch permit expiry must be in the future and timezone-aware")
        now = _now()
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                existing = conn.execute(
                    "SELECT * FROM motor_dispatch_permits WHERE permit_id=?", (permit_id,)
                ).fetchone()
                if existing is not None:
                    expected = (intent_id, motor_id, request_digest, expires_at, created_by)
                    actual = (existing["intent_id"], existing["motor_id"],
                              existing["request_digest"], existing["expires_at"],
                              existing["created_by"])
                    if actual != expected:
                        raise ConflictError("dispatch permit id was reused with different content")
                    conn.commit()
                    return dict(existing)
                motor = conn.execute(
                    "SELECT status,lifecycle_generation FROM execution_motors WHERE motor_id=?",
                    (motor_id,),
                ).fetchone()
                if motor is None or motor["status"] != "ACTIVE":
                    raise AuthorizationError("dispatch target motor is not active")
                conn.execute(
                    """INSERT INTO motor_dispatch_permits
                       (permit_id,intent_id,motor_id,request_digest,lifecycle_generation,
                        status,expires_at,created_by,created_at)
                       VALUES(?,?,?,?,?,'ISSUED',?,?,?)""",
                    (permit_id, intent_id, motor_id, request_digest,
                     motor["lifecycle_generation"], expires_at, created_by, now),
                )
                self._event(conn, "motor_dispatch_permit", permit_id, "DISPATCH_PERMIT_ISSUED",
                            now, {"intent_id": intent_id, "motor_id": motor_id,
                                  "lifecycle_generation": motor["lifecycle_generation"],
                                  "expires_at": expires_at, "created_by": created_by})
                row = conn.execute(
                    "SELECT * FROM motor_dispatch_permits WHERE permit_id=?", (permit_id,)
                ).fetchone()
                conn.commit()
                return dict(row)
            except Exception:
                conn.rollback()
                raise

    def consume_dispatch_permit(self, permit_id: str, intent_id: str, motor_id: str,
                               request_digest: str) -> dict:
        """Atomically consume a permit only while its motor generation remains ACTIVE."""
        permit_id = _required(permit_id, "permit_id", 128)
        intent_id = _required(intent_id, "intent_id", 128)
        motor_id = _required(motor_id, "motor_id", 128)
        request_digest = _required(request_digest, "request_digest", 128)
        now = _now()
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                permit = conn.execute(
                    "SELECT * FROM motor_dispatch_permits WHERE permit_id=?", (permit_id,)
                ).fetchone()
                if permit is None:
                    raise NotFoundError("dispatch permit not found")
                if (permit["intent_id"], permit["motor_id"], permit["request_digest"]) != (
                    intent_id, motor_id, request_digest
                ):
                    raise AuthorizationError("dispatch permit scope or digest mismatch")
                if permit["status"] == "CONSUMED":
                    conn.commit()
                    return dict(permit)
                if permit["status"] != "ISSUED":
                    raise AuthorizationError("dispatch permit is not consumable")
                expiry = datetime.fromisoformat(permit["expires_at"].replace("Z", "+00:00"))
                motor = conn.execute(
                    "SELECT status,lifecycle_generation FROM execution_motors WHERE motor_id=?",
                    (motor_id,),
                ).fetchone()
                if expiry.astimezone(timezone.utc) <= datetime.now(timezone.utc):
                    conn.execute("UPDATE motor_dispatch_permits SET status='EXPIRED' WHERE permit_id=?",
                                 (permit_id,))
                    self._event(conn, "motor_dispatch_permit", permit_id, "DISPATCH_PERMIT_EXPIRED",
                                now, {"motor_id": motor_id, "intent_id": intent_id})
                    conn.commit()
                    raise AuthorizationError("dispatch permit has expired")
                if (motor is None or motor["status"] != "ACTIVE"
                        or motor["lifecycle_generation"] != permit["lifecycle_generation"]):
                    conn.execute("UPDATE motor_dispatch_permits SET status='INVALIDATED' WHERE permit_id=?",
                                 (permit_id,))
                    self._event(conn, "motor_dispatch_permit", permit_id,
                                "DISPATCH_PERMIT_INVALIDATED", now,
                                {"motor_id": motor_id, "intent_id": intent_id})
                    conn.commit()
                    raise AuthorizationError("dispatch permit was invalidated by motor lifecycle change")
                conn.execute(
                    "UPDATE motor_dispatch_permits SET status='CONSUMED',consumed_at=? WHERE permit_id=?",
                    (now, permit_id),
                )
                self._event(conn, "motor_dispatch_permit", permit_id, "DISPATCH_PERMIT_CONSUMED",
                            now, {"motor_id": motor_id, "intent_id": intent_id})
                result = conn.execute(
                    "SELECT * FROM motor_dispatch_permits WHERE permit_id=?", (permit_id,)
                ).fetchone()
                conn.commit()
                return dict(result)
            except Exception:
                if conn.in_transaction:
                    conn.rollback()
                raise

    def register_motor(self, motor_id: str, motor_type: str, *, created_by: str) -> MotorRecord:
        motor_id = _required(motor_id, "motor_id", 128)
        motor_type = _required(motor_type, "motor_type", 64)
        created_by = _required(created_by, "created_by", 513)
        now = _now()
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                if conn.execute("SELECT 1 FROM execution_motors WHERE motor_id=?",
                                (motor_id,)).fetchone():
                    raise ConflictError("motor_id is already registered")
                conn.execute(
                    """INSERT INTO execution_motors
                       (motor_id,motor_type,status,created_by,created_at,updated_at)
                       VALUES(?,?, 'ACTIVE',?,?,?)""",
                    (motor_id, motor_type, created_by, now, now),
                )
                self._event(conn, "motor", motor_id, "MOTOR_REGISTERED", now,
                            {"motor_type": motor_type, "created_by": created_by})
                row = conn.execute("SELECT * FROM execution_motors WHERE motor_id=?",
                                   (motor_id,)).fetchone()
                conn.commit()
                return self._motor(row)
            except Exception:
                conn.rollback()
                raise

    def bind_principal(self, issuer: str, principal_id: str, motor_id: str,
                       *, created_by: str) -> MotorBinding:
        issuer = _required(issuer, "issuer", 256)
        principal_id = _required(principal_id, "principal_id", 256)
        motor_id = _required(motor_id, "motor_id", 128)
        created_by = _required(created_by, "created_by", 256)
        now = _now()
        import uuid
        binding_id = f"mb_{uuid.uuid4().hex}"
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                motor = conn.execute(
                    "SELECT status FROM execution_motors WHERE motor_id=?", (motor_id,)
                ).fetchone()
                if motor is None:
                    raise NotFoundError("execution motor is not registered")
                if motor["status"] != "ACTIVE":
                    raise AuthorizationError("execution motor is not active")
                existing = conn.execute(
                    """SELECT binding_id FROM motor_workload_bindings
                       WHERE issuer=? AND principal_id=? AND status='ACTIVE'""",
                    (issuer, principal_id),
                ).fetchone()
                if existing:
                    raise ConflictError("workload principal already has an active motor binding")
                conn.execute(
                    """INSERT INTO motor_workload_bindings
                       (binding_id,issuer,principal_id,motor_id,status,created_by,created_at)
                       VALUES(?,?,?,?, 'ACTIVE',?,?)""",
                    (binding_id, issuer, principal_id, motor_id, created_by, now),
                )
                self._event(conn, "workload_binding", binding_id, "WORKLOAD_BOUND", now,
                            {"issuer": issuer, "principal_id": principal_id,
                             "motor_id": motor_id, "created_by": created_by})
                row = conn.execute(
                    "SELECT * FROM motor_workload_bindings WHERE binding_id=?", (binding_id,)
                ).fetchone()
                conn.commit()
                return self._binding(row)
            except Exception:
                conn.rollback()
                raise

    def resolve(self, issuer: str, principal_id: str) -> MotorBinding:
        issuer = _required(issuer, "issuer", 256)
        principal_id = _required(principal_id, "principal_id", 256)
        with closing(self._connect()) as conn:
            row = conn.execute(
                """SELECT b.* FROM motor_workload_bindings b
                   JOIN execution_motors m ON m.motor_id=b.motor_id
                   WHERE b.issuer=? AND b.principal_id=?
                     AND b.status='ACTIVE' AND m.status='ACTIVE'""",
                (issuer, principal_id),
            ).fetchone()
        if row is None:
            raise AuthorizationError("verified workload has no active SCC motor binding")
        return self._binding(row)

    def assert_principal_binding(self, principal) -> MotorBinding:
        """Resolve a verified principal exclusively through SCC's persisted workload mapping.

        AuthenticatedPrincipal intentionally carries no motor_id: the trusted issuer
        authenticates the workload subject, while SCC governance owns its motor
        assignment. A client-supplied motor claim is therefore neither required nor
        accepted as authority at this boundary.
        """
        issuer = getattr(principal, "issuer", None)
        principal_id = getattr(principal, "principal_id", None)
        if not isinstance(issuer, str) or not isinstance(principal_id, str):
            raise AuthorizationError("authenticated workload identity is incomplete")
        return self.resolve(issuer, principal_id)

    def revoke_binding(self, issuer: str, principal_id: str, *, revoked_by: str,
                       reason: str) -> MotorBinding:
        issuer = _required(issuer, "issuer", 256)
        principal_id = _required(principal_id, "principal_id", 256)
        revoked_by = _required(revoked_by, "revoked_by", 513)
        reason = _required(reason, "reason", 512)
        now = _now()
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute(
                    """SELECT * FROM motor_workload_bindings
                       WHERE issuer=? AND principal_id=? AND status='ACTIVE'""",
                    (issuer, principal_id),
                ).fetchone()
                if row is None:
                    raise NotFoundError("active workload binding not found")
                conn.execute(
                    """UPDATE motor_workload_bindings
                       SET status='REVOKED',revoked_by=?,revoked_at=?,revocation_reason=?
                       WHERE binding_id=? AND status='ACTIVE'""",
                    (revoked_by, now, reason, row["binding_id"]),
                )
                self._event(conn, "workload_binding", row["binding_id"],
                            "WORKLOAD_BINDING_REVOKED", now,
                            {"issuer": issuer, "principal_id": principal_id,
                             "motor_id": row["motor_id"], "revoked_by": revoked_by,
                             "reason": reason})
                updated = conn.execute(
                    "SELECT * FROM motor_workload_bindings WHERE binding_id=?",
                    (row["binding_id"],),
                ).fetchone()
                conn.commit()
                return self._binding(updated)
            except Exception:
                conn.rollback()
                raise

    def set_motor_status(self, motor_id: str, status: str, *, changed_by: str,
                         reason: str) -> MotorRecord:
        motor_id = _required(motor_id, "motor_id", 128)
        changed_by = _required(changed_by, "changed_by", 513)
        reason = _required(reason, "reason", 512)
        if not isinstance(status, str) or status not in {"ACTIVE", "SUSPENDED", "REVOKED"}:
            raise ValidationError("status must be ACTIVE, SUSPENDED or REVOKED")
        now = _now()
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute(
                    "SELECT * FROM execution_motors WHERE motor_id=?", (motor_id,)
                ).fetchone()
                if row is None:
                    raise NotFoundError("execution motor is not registered")
                if row["status"] == "REVOKED" and status != "REVOKED":
                    raise ConflictError("revoked motor cannot be reactivated")
                generation = row["lifecycle_generation"]
                if row["status"] != status:
                    generation += 1
                conn.execute(
                    "UPDATE execution_motors SET status=?,updated_at=?,lifecycle_generation=? WHERE motor_id=?",
                    (status, now, generation, motor_id),
                )
                if row["status"] == "ACTIVE" and status != "ACTIVE":
                    invalidated = conn.execute(
                        "UPDATE motor_dispatch_permits SET status='INVALIDATED' "
                        "WHERE motor_id=? AND status='ISSUED'", (motor_id,)
                    ).rowcount
                else:
                    invalidated = 0
                self._event(conn, "motor", motor_id, "MOTOR_STATUS_CHANGED", now,
                            {"from": row["status"], "to": status,
                             "changed_by": changed_by, "reason": reason,
                             "lifecycle_generation": generation,
                             "invalidated_dispatch_permits": invalidated})
                updated = conn.execute(
                    "SELECT * FROM execution_motors WHERE motor_id=?", (motor_id,)
                ).fetchone()
                conn.commit()
                return self._motor(updated)
            except Exception:
                conn.rollback()
                raise
