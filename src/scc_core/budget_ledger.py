"""Transactional, conservative token/cost budget reservations for SCC.

This ledger is deliberately separate from runtime dispatch. It records budget
holds before submission and settles only from usage reported by a trusted caller.
Unknown usage retains its reservation; it is never interpreted as zero.
"""
from __future__ import annotations

import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from .errors import ConflictError, NotFoundError, ValidationError
from .execution_governance import ExecutionGovernanceStore
from .models import new_id, utc_now


@dataclass(frozen=True, slots=True)
class BudgetReservation:
    reservation_id: str
    authorization_id: str
    intent_id: str
    reserved_tokens: int | None
    reserved_cost_microunits: int | None
    actual_tokens: int | None
    actual_cost_microunits: int | None
    state: str
    created_at: str
    updated_at: str


class BudgetLedger:
    """Durable per-authorization budget holds with idempotent settlement."""

    def __init__(self, database: str | Path) -> None:
        self.database = str(database)
        if self.database != ":memory:":
            Path(self.database).expanduser().parent.mkdir(parents=True, exist_ok=True)
        # Ensure core and governance tables exist before ledger foreign keys.
        ExecutionGovernanceStore(self.database)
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
                CREATE TABLE IF NOT EXISTS budget_reservations (
                    reservation_id TEXT PRIMARY KEY,
                    authorization_id TEXT NOT NULL
                        REFERENCES execution_authorizations(authorization_id),
                    intent_id TEXT NOT NULL UNIQUE
                        REFERENCES dispatch_intents(intent_id),
                    reserved_tokens INTEGER CHECK(reserved_tokens IS NULL OR reserved_tokens > 0),
                    reserved_cost_microunits INTEGER
                        CHECK(reserved_cost_microunits IS NULL OR reserved_cost_microunits > 0),
                    actual_tokens INTEGER CHECK(actual_tokens IS NULL OR actual_tokens >= 0),
                    actual_cost_microunits INTEGER
                        CHECK(actual_cost_microunits IS NULL OR actual_cost_microunits >= 0),
                    state TEXT NOT NULL CHECK(state IN ('RESERVED','SETTLED','UNKNOWN')),
                    settlement_digest TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS budget_events (
                    event_id TEXT PRIMARY KEY,
                    reservation_id TEXT NOT NULL
                        REFERENCES budget_reservations(reservation_id),
                    event_type TEXT NOT NULL,
                    occurred_at TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                );
                CREATE TRIGGER IF NOT EXISTS budget_events_no_update
                    BEFORE UPDATE ON budget_events
                    BEGIN SELECT RAISE(ABORT, 'budget evidence is append-only'); END;
                CREATE TRIGGER IF NOT EXISTS budget_events_no_delete
                    BEFORE DELETE ON budget_events
                    BEGIN SELECT RAISE(ABORT, 'budget evidence is append-only'); END;
            """)

    @staticmethod
    def _positive_or_none(value: int | None, field: str) -> None:
        if value is not None and (
            isinstance(value, bool) or not isinstance(value, int) or value <= 0
        ):
            raise ValidationError(f"{field} must be a positive integer or None")

    @staticmethod
    def _actual_or_none(value: int | None, field: str) -> None:
        if value is not None and (
            isinstance(value, bool) or not isinstance(value, int) or value < 0
        ):
            raise ValidationError(f"{field} must be a non-negative integer or None")

    @staticmethod
    def _record(conn: sqlite3.Connection, row: sqlite3.Row) -> BudgetReservation:
        return BudgetReservation(
            row["reservation_id"], row["authorization_id"], row["intent_id"],
            row["reserved_tokens"], row["reserved_cost_microunits"],
            row["actual_tokens"], row["actual_cost_microunits"],
            row["state"], row["created_at"], row["updated_at"],
        )

    @staticmethod
    def _event(conn: sqlite3.Connection, reservation_id: str,
               event_type: str, payload: str) -> None:
        conn.execute(
            "INSERT INTO budget_events VALUES(?,?,?,?,?)",
            (new_id("bev"), reservation_id, event_type, utc_now(), payload),
        )


    def usage_attribution(self, *, project_id: str | None = None) -> list[dict]:
        """Read-only settled/reserved usage grouped by SCC execution identity.

        Provider/model attribution is intentionally omitted until a trusted
        provider receipt contract supplies those identifiers.
        """
        if project_id is not None and (
            not isinstance(project_id, str) or not project_id.strip()
        ):
            raise ValidationError("project_id must be a non-empty string")
        where = " WHERE i.project_id=?" if project_id else ""
        params = (project_id,) if project_id else ()
        sql = """
            SELECT i.project_id, a.principal_id, COALESCE(i.motor_id, a.motor_id) AS motor_id,
                   r.state, COUNT(*) AS executions,
                   SUM(COALESCE(r.reserved_tokens, 0)) AS reserved_tokens,
                   SUM(COALESCE(r.reserved_cost_microunits, 0)) AS reserved_cost_microunits,
                   SUM(COALESCE(r.actual_tokens, 0)) AS actual_tokens,
                   SUM(COALESCE(r.actual_cost_microunits, 0)) AS actual_cost_microunits
            FROM budget_reservations r
            JOIN execution_authorizations a ON a.authorization_id=r.authorization_id
            JOIN dispatch_intents i ON i.intent_id=r.intent_id
        """ + where + """
            GROUP BY i.project_id, a.principal_id, COALESCE(i.motor_id, a.motor_id), r.state
            ORDER BY i.project_id, a.principal_id, motor_id, r.state
        """
        with closing(self._connect()) as conn:
            rows = conn.execute(sql, params).fetchall()
        return [dict(row) for row in rows]

    def reserve(
        self, intent_id: str, *, reserved_tokens: int | None = None,
        reserved_cost_microunits: int | None = None,
    ) -> tuple[BudgetReservation, bool]:
        self._positive_or_none(reserved_tokens, "reserved_tokens")
        self._positive_or_none(reserved_cost_microunits, "reserved_cost_microunits")
        if reserved_tokens is None and reserved_cost_microunits is None:
            raise ValidationError("At least one budget dimension must be reserved")
        import json

        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            intent = conn.execute(
                """SELECT i.*,a.limits_json,a.decision,a.expires_at,a.revoked_at
                   FROM dispatch_intents i
                   JOIN execution_authorizations a
                   ON a.authorization_id=i.authorization_id WHERE i.intent_id=?""",
                (intent_id,),
            ).fetchone()
            if intent is None:
                raise NotFoundError(f"Dispatch intent not found: {intent_id}")
            # Idempotent retries retrieve the existing hold even after the
            # intent advances or its authorization is later revoked/expired.
            # This path cannot create or enlarge a reservation.
            existing = conn.execute(
                "SELECT * FROM budget_reservations WHERE intent_id=?", (intent_id,)
            ).fetchone()
            if existing is not None:
                if (existing["reserved_tokens"] != reserved_tokens or
                    existing["reserved_cost_microunits"] != reserved_cost_microunits):
                    raise ConflictError("Intent already has a different budget reservation")
                conn.commit()
                return self._record(conn, existing), False

            if intent["state"] not in {"PREPARED", "CLAIMED"}:
                raise ConflictError("Budget must be reserved before submission starts")
            from datetime import datetime, timezone
            expiry = datetime.fromisoformat(intent["expires_at"].replace("Z", "+00:00"))
            if (intent["decision"] != "ALLOW" or intent["revoked_at"] is not None
                    or expiry <= datetime.now(timezone.utc)):
                raise ConflictError("Execution authorization is not active")

            limits = json.loads(intent["limits_json"])
            for dimension, requested, ceiling in (
                ("tokens", reserved_tokens, limits.get("max_tokens")),
                ("cost_microunits", reserved_cost_microunits, limits.get("max_cost_microunits")),
            ):
                if requested is not None and ceiling is None:
                    raise ValidationError(f"Authorization has no max_{dimension} ceiling")
                if requested is not None and requested > ceiling:
                    raise ConflictError(f"Reservation exceeds authorization max_{dimension}")

            totals = conn.execute(
                """SELECT
                     COALESCE(SUM(CASE WHEN state='SETTLED' THEN actual_tokens
                                       ELSE reserved_tokens END),0) AS tokens,
                     COALESCE(SUM(CASE WHEN state='SETTLED' THEN actual_cost_microunits
                                       ELSE reserved_cost_microunits END),0) AS cost
                   FROM budget_reservations WHERE authorization_id=?""",
                (intent["authorization_id"],),
            ).fetchone()
            # UNKNOWN holds its full reservation. A settled dimension with NULL
            # actual usage is invalidated below; never silently count it as zero.
            if reserved_tokens is not None:
                if totals["tokens"] + reserved_tokens > limits["max_tokens"]:
                    raise ConflictError("Token budget exhausted")
            if reserved_cost_microunits is not None:
                if totals["cost"] + reserved_cost_microunits > limits["max_cost_microunits"]:
                    raise ConflictError("Cost budget exhausted")

            now, reservation_id = utc_now(), new_id("bud")
            conn.execute(
                """INSERT INTO budget_reservations(
                    reservation_id,authorization_id,intent_id,reserved_tokens,
                    reserved_cost_microunits,actual_tokens,actual_cost_microunits,
                    state,settlement_digest,created_at,updated_at
                ) VALUES(?,?,?,?,?,NULL,NULL,'RESERVED',NULL,?,?)""",
                (reservation_id, intent["authorization_id"], intent_id,
                 reserved_tokens, reserved_cost_microunits, now, now),
            )
            self._event(conn, reservation_id, "budget.reserved", json.dumps({
                "reserved_tokens": reserved_tokens,
                "reserved_cost_microunits": reserved_cost_microunits,
            }, sort_keys=True, separators=(",", ":")))
            row = conn.execute(
                "SELECT * FROM budget_reservations WHERE reservation_id=?",
                (reservation_id,),
            ).fetchone()
            conn.commit()
            return self._record(conn, row), True

    def settle(
        self, intent_id: str, *, actual_tokens: int | None = None,
        actual_cost_microunits: int | None = None, usage_digest: str,
    ) -> BudgetReservation:
        self._actual_or_none(actual_tokens, "actual_tokens")
        self._actual_or_none(actual_cost_microunits, "actual_cost_microunits")
        if not usage_digest or not usage_digest.strip():
            raise ValidationError("usage_digest is required")
        if actual_tokens is None and actual_cost_microunits is None:
            raise ValidationError("At least one actual usage dimension is required")
        import json

        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM budget_reservations WHERE intent_id=?", (intent_id,)
            ).fetchone()
            if row is None:
                raise NotFoundError(f"Budget reservation not found for intent: {intent_id}")
            if row["state"] == "SETTLED":
                if (row["actual_tokens"] == actual_tokens and
                    row["actual_cost_microunits"] == actual_cost_microunits and
                    row["settlement_digest"] == usage_digest):
                    conn.commit()
                    return self._record(conn, row)
                raise ConflictError("Budget reservation already settled with different usage")
            if row["state"] != "RESERVED":
                raise ConflictError("Unknown budget usage cannot be settled without reconciliation")
            if row["reserved_tokens"] is not None and actual_tokens is None:
                raise ValidationError("Token usage is required to settle a token reservation")
            if row["reserved_cost_microunits"] is not None and actual_cost_microunits is None:
                raise ValidationError("Cost usage is required to settle a cost reservation")
            if actual_tokens is not None and row["reserved_tokens"] is None:
                raise ValidationError("Token usage was not reserved")
            if actual_cost_microunits is not None and row["reserved_cost_microunits"] is None:
                raise ValidationError("Cost usage was not reserved")
            now = utc_now()
            conn.execute(
                """UPDATE budget_reservations SET state='SETTLED',actual_tokens=?,
                   actual_cost_microunits=?,settlement_digest=?,updated_at=?
                   WHERE intent_id=?""",
                (actual_tokens, actual_cost_microunits, usage_digest, now, intent_id),
            )
            self._event(conn, row["reservation_id"], "budget.settled", json.dumps({
                "actual_tokens": actual_tokens,
                "actual_cost_microunits": actual_cost_microunits,
                "usage_digest": usage_digest,
            }, sort_keys=True, separators=(",", ":")))
            updated = conn.execute(
                "SELECT * FROM budget_reservations WHERE intent_id=?", (intent_id,)
            ).fetchone()
            conn.commit()
            return self._record(conn, updated)

    def mark_unknown(self, intent_id: str, *, reason: str) -> BudgetReservation:
        if not reason or not reason.strip():
            raise ValidationError("reason is required")
        import json

        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM budget_reservations WHERE intent_id=?", (intent_id,)
            ).fetchone()
            if row is None:
                raise NotFoundError(f"Budget reservation not found for intent: {intent_id}")
            if row["state"] == "UNKNOWN":
                conn.commit()
                return self._record(conn, row)
            if row["state"] != "RESERVED":
                raise ConflictError("Only a reserved budget can become unknown")
            now = utc_now()
            conn.execute(
                "UPDATE budget_reservations SET state='UNKNOWN',updated_at=? WHERE intent_id=?",
                (now, intent_id),
            )
            self._event(conn, row["reservation_id"], "budget.usage_unknown",
                        json.dumps({"reason": reason.strip()}, sort_keys=True))
            updated = conn.execute(
                "SELECT * FROM budget_reservations WHERE intent_id=?", (intent_id,)
            ).fetchone()
            conn.commit()
            return self._record(conn, updated)

    def reconcile_unknown(
        self, intent_id: str, *, terminal_status: str,
        actual_tokens: int | None = None,
        actual_cost_microunits: int | None = None,
        usage_digest: str, evidence_digest: str,
    ) -> BudgetReservation:
        """Settle UNKNOWN only from externally verified terminal evidence.

        The caller is responsible for verifying the runtime/provider receipt.
        This method stores its immutable digest; it does not authenticate a
        remote provider or infer usage from a terminal status.
        """
        self._actual_or_none(actual_tokens, "actual_tokens")
        self._actual_or_none(actual_cost_microunits, "actual_cost_microunits")
        terminal = terminal_status.strip().upper() if isinstance(terminal_status, str) else ""
        if terminal not in {"SUCCEEDED", "FAILED", "CANCELLED"}:
            raise ValidationError("A confirmed terminal runtime status is required")
        if not usage_digest or not usage_digest.strip():
            raise ValidationError("usage_digest is required")
        if not evidence_digest or not evidence_digest.strip():
            raise ValidationError("evidence_digest is required")
        import json

        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM budget_reservations WHERE intent_id=?", (intent_id,)
            ).fetchone()
            if row is None:
                raise NotFoundError(f"Budget reservation not found for intent: {intent_id}")
            if row["state"] != "UNKNOWN":
                raise ConflictError("Only UNKNOWN reservations can be reconciled")
            if row["reserved_tokens"] is not None and actual_tokens is None:
                raise ValidationError("Token usage is required to reconcile this reservation")
            if row["reserved_cost_microunits"] is not None and actual_cost_microunits is None:
                raise ValidationError("Cost usage is required to reconcile this reservation")
            if actual_tokens is not None and row["reserved_tokens"] is None:
                raise ValidationError("Token usage was not reserved")
            if actual_cost_microunits is not None and row["reserved_cost_microunits"] is None:
                raise ValidationError("Cost usage was not reserved")
            receipt_digest = usage_digest.strip()
            now = utc_now()
            conn.execute(
                """UPDATE budget_reservations SET state='SETTLED',actual_tokens=?,
                   actual_cost_microunits=?,settlement_digest=?,updated_at=?
                   WHERE intent_id=?""",
                (actual_tokens, actual_cost_microunits, receipt_digest, now, intent_id),
            )
            self._event(conn, row["reservation_id"], "budget.unknown_reconciled", json.dumps({
                "terminal_status": terminal,
                "actual_tokens": actual_tokens,
                "actual_cost_microunits": actual_cost_microunits,
                "usage_digest": receipt_digest,
                "evidence_digest": evidence_digest.strip(),
            }, sort_keys=True, separators=(",", ":")))
            updated = conn.execute(
                "SELECT * FROM budget_reservations WHERE intent_id=?", (intent_id,)
            ).fetchone()
            conn.commit()
            return self._record(conn, updated)

    def reconcile_execution(
        self, intent_id: str, *, worker_id: str, fencing_token: int,
        runtime_name: str, runtime_execution_id: str, terminal_status: str,
        actual_tokens: int | None = None,
        actual_cost_microunits: int | None = None,
        usage_digest: str, evidence_digest: str,
    ) -> BudgetReservation:
        """Atomically close a fenced UNKNOWN execution and its budget hold.

        The caller must first inspect and authenticate the runtime evidence.
        This method verifies SCC identity, lease ownership and terminal state,
        then commits both ledgers in one SQLite transaction.
        """
        import json
        from datetime import datetime, timezone

        self._actual_or_none(actual_tokens, "actual_tokens")
        self._actual_or_none(actual_cost_microunits, "actual_cost_microunits")
        if not isinstance(worker_id, str) or not worker_id.strip():
            raise ValidationError("worker_id is required")
        if isinstance(fencing_token, bool) or not isinstance(fencing_token, int) or fencing_token < 1:
            raise ValidationError("fencing_token must be a positive integer")
        for value, field in ((runtime_name, "runtime_name"),
                             (runtime_execution_id, "runtime_execution_id"),
                             (usage_digest, "usage_digest"),
                             (evidence_digest, "evidence_digest")):
            if not isinstance(value, str) or not value.strip():
                raise ValidationError(f"{field} is required")
        terminal = terminal_status.strip().upper() if isinstance(terminal_status, str) else ""
        if terminal not in {"SUCCEEDED", "FAILED", "CANCELLED"}:
            raise ValidationError("A confirmed terminal runtime status is required")

        now = datetime.now(timezone.utc)
        now_text = now.isoformat(timespec="microseconds")
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            intent = conn.execute(
                "SELECT * FROM dispatch_intents WHERE intent_id=?", (intent_id,)
            ).fetchone()
            reservation = conn.execute(
                "SELECT * FROM budget_reservations WHERE intent_id=?", (intent_id,)
            ).fetchone()
            if intent is None:
                raise NotFoundError(f"Dispatch intent not found: {intent_id}")
            if reservation is None:
                raise NotFoundError(f"Budget reservation not found for intent: {intent_id}")

            # A retry after a committed transaction is safe only when every
            # terminal identity and usage value matches the committed receipt.
            if intent["state"] in {"SUCCEEDED", "FAILED", "CANCELLED"} and reservation["state"] == "SETTLED":
                same = (
                    intent["state"] == terminal
                    and intent["runtime_name"] == runtime_name.strip()
                    and intent["runtime_execution_id"] == runtime_execution_id.strip()
                    and intent["reconciliation_evidence_digest"] == evidence_digest.strip()
                    and reservation["actual_tokens"] == actual_tokens
                    and reservation["actual_cost_microunits"] == actual_cost_microunits
                    and reservation["settlement_digest"] == usage_digest.strip()
                )
                if not same:
                    raise ConflictError("Execution was already reconciled with different evidence")
                conn.commit()
                return self._record(conn, reservation)

            if intent["state"] != "RECONCILING":
                raise ConflictError("Intent is not claimed for reconciliation")
            if (intent["claim_owner"] != worker_id.strip()
                    or intent["fencing_token"] != fencing_token):
                raise ConflictError("Reconciliation claim is stale or owned by another worker")
            if not intent["claim_expires_at"]:
                raise ConflictError("Reconciliation lease is missing")
            expiry = datetime.fromisoformat(intent["claim_expires_at"].replace("Z", "+00:00"))
            if expiry.tzinfo is None or expiry.astimezone(timezone.utc) <= now:
                raise ConflictError("Reconciliation lease has expired")
            if (intent["runtime_name"] != runtime_name.strip()
                    or intent["runtime_execution_id"] != runtime_execution_id.strip()):
                raise ConflictError("Runtime identity does not match the persisted execution")
            if reservation["state"] != "UNKNOWN":
                raise ConflictError("Budget reservation must be UNKNOWN before joint reconciliation")
            if reservation["reserved_tokens"] is not None and actual_tokens is None:
                raise ValidationError("Token usage is required to reconcile this reservation")
            if reservation["reserved_cost_microunits"] is not None and actual_cost_microunits is None:
                raise ValidationError("Cost usage is required to reconcile this reservation")
            if actual_tokens is not None and reservation["reserved_tokens"] is None:
                raise ValidationError("Token usage was not reserved")
            if actual_cost_microunits is not None and reservation["reserved_cost_microunits"] is None:
                raise ValidationError("Cost usage was not reserved")

            conn.execute(
                """UPDATE dispatch_intents SET state=?,reconciliation_evidence_digest=?,
                   claim_owner=NULL,claim_expires_at=NULL,updated_at=? WHERE intent_id=?""",
                (terminal, evidence_digest.strip(), now_text, intent_id),
            )
            conn.execute(
                """UPDATE budget_reservations SET state='SETTLED',actual_tokens=?,
                   actual_cost_microunits=?,settlement_digest=?,updated_at=?
                   WHERE intent_id=?""",
                (actual_tokens, actual_cost_microunits, usage_digest.strip(),
                 now_text, intent_id),
            )
            governance_payload = json.dumps({
                "terminal_status": terminal,
                "runtime_name": runtime_name.strip(),
                "runtime_execution_id": runtime_execution_id.strip(),
                "evidence_digest": evidence_digest.strip(),
                "worker_id": worker_id.strip(),
                "fencing_token": fencing_token,
                "budget_settled": True,
            }, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
            conn.execute(
                """INSERT INTO governance_events VALUES(?,?,?,?,?,?)""",
                (new_id("gev"), "dispatch_intent", intent_id,
                 "execution.reconciliation_and_budget_settled", now_text,
                 governance_payload),
            )
            budget_payload = json.dumps({
                "terminal_status": terminal,
                "actual_tokens": actual_tokens,
                "actual_cost_microunits": actual_cost_microunits,
                "usage_digest": usage_digest.strip(),
                "evidence_digest": evidence_digest.strip(),
            }, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
            self._event(
                conn, reservation["reservation_id"],
                "budget.unknown_reconciled_atomically", budget_payload,
            )
            updated = conn.execute(
                "SELECT * FROM budget_reservations WHERE intent_id=?", (intent_id,)
            ).fetchone()
            conn.commit()
            return self._record(conn, updated)

    def get(self, intent_id: str) -> BudgetReservation:
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT * FROM budget_reservations WHERE intent_id=?", (intent_id,)
            ).fetchone()
        if row is None:
            raise NotFoundError(f"Budget reservation not found for intent: {intent_id}")
        return self._record(conn, row)
