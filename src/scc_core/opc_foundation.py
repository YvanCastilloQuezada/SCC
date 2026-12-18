"""SCC OPC Foundation: minimal, auditable organizational and authorization core.

Uses only the Python standard library. This module is deliberately independent
of execution runtimes (including CAYU); it governs identities, assignments and
authorization decisions but never executes external actions.
"""
from __future__ import annotations

import json
import math
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator


SCHEMA_VERSION = 10
DECISIONS = {"ALLOW", "DENY", "REQUIRES_APPROVAL"}


class OPCError(Exception):
    """Base exception for OPC Foundation."""


class ValidationError(OPCError):
    """Invalid domain input."""


class NotFoundError(OPCError):
    """Requested entity does not exist."""


class ConflictError(OPCError):
    """A uniqueness or state conflict occurred."""


def _id() -> str:
    return str(uuid.uuid4())


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _required(value: str, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValidationError(f"{field} is required")
    return value.strip()


class OPCFoundation:
    """Persistent OPC registry and policy decision point.

    All writes are transactional. Authorization is default-deny. Grants are
    bound to an agent and a position; optional resource_scope is exact-match.
    """

    def __init__(self, database: str | Path):
        self.database = str(database)
        if self.database != ":memory:":
            Path(self.database).parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.database, timeout=10, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 10000")
        return conn

    @contextmanager
    def _read(self) -> Iterator[sqlite3.Connection]:
        """Open a read connection and always close it after use."""
        conn = self._connect()
        try:
            yield conn
        finally:
            conn.close()

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _initialize(self) -> None:
        with self._tx() as c:
            c.executescript("""
            CREATE TABLE IF NOT EXISTS opc_company (
              id TEXT PRIMARY KEY, legal_name TEXT NOT NULL,
              country_code TEXT NOT NULL, currency TEXT NOT NULL,
              created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS opc_owner (
              id TEXT PRIMARY KEY, company_id TEXT NOT NULL UNIQUE
                REFERENCES opc_company(id),
              display_name TEXT NOT NULL, legal_identifier_ref TEXT,
              created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS org_units (
              id TEXT PRIMARY KEY, company_id TEXT NOT NULL REFERENCES opc_company(id),
              parent_id TEXT REFERENCES org_units(id), name TEXT NOT NULL,
              created_at TEXT NOT NULL, UNIQUE(company_id, name, parent_id)
            );
            CREATE TABLE IF NOT EXISTS positions (
              id TEXT PRIMARY KEY, company_id TEXT NOT NULL REFERENCES opc_company(id),
              org_unit_id TEXT REFERENCES org_units(id), code TEXT NOT NULL,
              title TEXT NOT NULL, mandate TEXT NOT NULL DEFAULT '',
              active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)),
              created_at TEXT NOT NULL, UNIQUE(company_id, code)
            );
            CREATE TABLE IF NOT EXISTS agents (
              id TEXT PRIMARY KEY, company_id TEXT NOT NULL REFERENCES opc_company(id),
              agent_key TEXT NOT NULL, display_name TEXT NOT NULL,
              provider TEXT, model_ref TEXT, status TEXT NOT NULL DEFAULT 'ACTIVE'
                CHECK(status IN ('ACTIVE','SUSPENDED','RETIRED')),
              created_at TEXT NOT NULL, UNIQUE(company_id, agent_key)
            );
            CREATE TABLE IF NOT EXISTS agent_assignments (
              id TEXT PRIMARY KEY, agent_id TEXT NOT NULL REFERENCES agents(id),
              position_id TEXT NOT NULL REFERENCES positions(id),
              starts_at TEXT NOT NULL, ends_at TEXT,
              UNIQUE(agent_id, position_id, starts_at)
            );
            CREATE TABLE IF NOT EXISTS permission_grants (
              id TEXT PRIMARY KEY, agent_id TEXT NOT NULL REFERENCES agents(id),
              position_id TEXT NOT NULL REFERENCES positions(id),
              permission TEXT NOT NULL, resource_scope TEXT NOT NULL DEFAULT '*',
              valid_until TEXT, granted_by TEXT NOT NULL,
              created_at TEXT NOT NULL, revoked_at TEXT
            );
            CREATE TABLE IF NOT EXISTS approval_policies (
              id TEXT PRIMARY KEY, company_id TEXT NOT NULL REFERENCES opc_company(id),
              permission TEXT NOT NULL, resource_scope TEXT NOT NULL DEFAULT '*',
              required_approver TEXT NOT NULL DEFAULT 'OWNER',
              active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1))
            );
            CREATE TABLE IF NOT EXISTS approvals (
              id TEXT PRIMARY KEY, agent_id TEXT NOT NULL REFERENCES agents(id),
              permission TEXT NOT NULL, resource TEXT NOT NULL,
              status TEXT NOT NULL CHECK(status IN ('PENDING','APPROVED','REJECTED')),
              requested_at TEXT NOT NULL, decided_at TEXT, decided_by TEXT, note TEXT,
              operation_id TEXT, payload_digest TEXT, policy_version INTEGER NOT NULL DEFAULT 1,
              expires_at TEXT, consumed_at TEXT
            );
            CREATE TABLE IF NOT EXISTS agent_contracts (
              id TEXT PRIMARY KEY, agent_id TEXT NOT NULL REFERENCES agents(id),
              position_id TEXT NOT NULL REFERENCES positions(id),
              version INTEGER NOT NULL, purpose TEXT NOT NULL,
              responsibilities_json TEXT NOT NULL, objectives_json TEXT NOT NULL,
              constraints_json TEXT NOT NULL, metrics_json TEXT NOT NULL,
              starts_at TEXT NOT NULL, ends_at TEXT, status TEXT NOT NULL
                CHECK(status IN ('ACTIVE','SUPERSEDED','REVOKED')),
              created_by TEXT NOT NULL, created_at TEXT NOT NULL,
              UNIQUE(agent_id, position_id, version)
            );
            CREATE INDEX IF NOT EXISTS idx_agent_contract_active
              ON agent_contracts(agent_id, position_id, status, ends_at);
            CREATE TABLE IF NOT EXISTS agent_metric_observations (
              id TEXT PRIMARY KEY,
              agent_id TEXT NOT NULL REFERENCES agents(id),
              contract_id TEXT NOT NULL REFERENCES agent_contracts(id),
              metric_id TEXT NOT NULL,
              period TEXT NOT NULL,
              value_json TEXT NOT NULL,
              evidence_ref TEXT,
              status TEXT NOT NULL CHECK(status IN ('PENDING','VERIFIED','REJECTED')),
              submitted_at TEXT NOT NULL,
              verified_at TEXT,
              verified_by TEXT,
              verification_note TEXT,
              UNIQUE(agent_id, contract_id, metric_id, period)
            );
            CREATE INDEX IF NOT EXISTS idx_metric_observation_lookup
              ON agent_metric_observations(agent_id, contract_id, metric_id, period, status);
            CREATE TABLE IF NOT EXISTS agent_performance_reviews (
              id TEXT PRIMARY KEY,
              agent_id TEXT NOT NULL REFERENCES agents(id),
              contract_id TEXT NOT NULL REFERENCES agent_contracts(id),
              period TEXT NOT NULL,
              reviewer_id TEXT NOT NULL,
              findings TEXT NOT NULL,
              strengths_json TEXT NOT NULL,
              gaps_json TEXT NOT NULL,
              recommendations_json TEXT NOT NULL,
              evidence_snapshot_json TEXT NOT NULL,
              created_at TEXT NOT NULL,
              UNIQUE(agent_id, contract_id, period)
            );
            CREATE INDEX IF NOT EXISTS idx_performance_reviews_agent_period
              ON agent_performance_reviews(agent_id, period, created_at);
            CREATE TABLE IF NOT EXISTS corporate_objectives (
              id TEXT PRIMARY KEY, company_id TEXT NOT NULL REFERENCES opc_company(id),
              parent_id TEXT REFERENCES corporate_objectives(id),
              level TEXT NOT NULL CHECK(level IN ('STRATEGIC','TACTICAL','OPERATIONAL')),
              scope_type TEXT NOT NULL CHECK(scope_type IN ('COMPANY','ORG_UNIT','POSITION','AGENT')),
              scope_id TEXT, title TEXT NOT NULL, description TEXT NOT NULL DEFAULT '',
              target_period TEXT NOT NULL,
              status TEXT NOT NULL CHECK(status IN ('DRAFT','ACTIVE','ON_HOLD','ACHIEVED','CANCELLED')),
              responsible_id TEXT NOT NULL, created_by TEXT NOT NULL, created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_objectives_parent ON corporate_objectives(parent_id,status);
            CREATE INDEX IF NOT EXISTS idx_objectives_scope ON corporate_objectives(scope_type,scope_id,status);
            CREATE TABLE IF NOT EXISTS objective_metric_links (
              id TEXT PRIMARY KEY, objective_id TEXT NOT NULL REFERENCES corporate_objectives(id),
              agent_id TEXT NOT NULL REFERENCES agents(id),
              contract_id TEXT NOT NULL REFERENCES agent_contracts(id),
              metric_id TEXT NOT NULL, created_by TEXT NOT NULL, created_at TEXT NOT NULL,
              UNIQUE(objective_id,agent_id,contract_id,metric_id)
            );
            CREATE TABLE IF NOT EXISTS opc_risks (
              id TEXT PRIMARY KEY, company_id TEXT NOT NULL REFERENCES opc_company(id),
              objective_id TEXT REFERENCES corporate_objectives(id),
              title TEXT NOT NULL, description TEXT NOT NULL DEFAULT '',
              category TEXT NOT NULL,
              likelihood INTEGER NOT NULL CHECK(likelihood BETWEEN 1 AND 5),
              impact INTEGER NOT NULL CHECK(impact BETWEEN 1 AND 5),
              response_strategy TEXT NOT NULL CHECK(response_strategy IN ('AVOID','MITIGATE','TRANSFER','ACCEPT')),
              owner_ref TEXT NOT NULL, due_date TEXT,
              status TEXT NOT NULL CHECK(status IN ('OPEN','MITIGATING','ACCEPTED','CLOSED')),
              residual_likelihood INTEGER CHECK(residual_likelihood BETWEEN 1 AND 5),
              residual_impact INTEGER CHECK(residual_impact BETWEEN 1 AND 5),
              created_by TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_opc_risks_status ON opc_risks(company_id,status);
            CREATE INDEX IF NOT EXISTS idx_opc_risks_objective ON opc_risks(objective_id,status);
            CREATE TABLE IF NOT EXISTS opc_objective_deviations (
              id TEXT PRIMARY KEY, company_id TEXT NOT NULL REFERENCES opc_company(id),
              objective_id TEXT NOT NULL REFERENCES corporate_objectives(id),
              risk_id TEXT REFERENCES opc_risks(id),
              period TEXT NOT NULL, deviation_type TEXT NOT NULL,
              severity TEXT NOT NULL CHECK(severity IN ('LOW','MODERATE','HIGH','CRITICAL')),
              description TEXT NOT NULL, expected_value_json TEXT, actual_value_json TEXT,
              cause TEXT NOT NULL DEFAULT '', owner_ref TEXT NOT NULL,
              due_date TEXT, status TEXT NOT NULL
                CHECK(status IN ('OPEN','UNDER_REVIEW','ACTION_PROPOSED','ADDRESSED','WAIVED','CLOSED')),
              evidence_ref TEXT, resolution_evidence_ref TEXT,
              created_by TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_objective_deviations_status
              ON opc_objective_deviations(company_id,status,severity);
            CREATE INDEX IF NOT EXISTS idx_objective_deviations_objective
              ON opc_objective_deviations(objective_id,period,status);
            CREATE TABLE IF NOT EXISTS opc_executive_escalations (
              id TEXT PRIMARY KEY, company_id TEXT NOT NULL REFERENCES opc_company(id),
              objective_id TEXT REFERENCES corporate_objectives(id),
              risk_id TEXT REFERENCES opc_risks(id),
              deviation_id TEXT REFERENCES opc_objective_deviations(id),
              corrective_action_id TEXT REFERENCES opc_corrective_actions(id),
              title TEXT NOT NULL, reason TEXT NOT NULL, decision_required TEXT NOT NULL,
              priority TEXT NOT NULL CHECK(priority IN ('NORMAL','HIGH','URGENT','CRITICAL')),
              requested_by TEXT NOT NULL, due_date TEXT,
              status TEXT NOT NULL CHECK(status IN ('OPEN','ACKNOWLEDGED','DECIDED','DISMISSED')),
              decision TEXT, decision_rationale TEXT, decided_by TEXT,
              decision_evidence_ref TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
              decided_at TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_executive_escalations_inbox
              ON opc_executive_escalations(company_id,status,priority,due_date);
            CREATE TABLE IF NOT EXISTS opc_corrective_actions (
              id TEXT PRIMARY KEY, company_id TEXT NOT NULL REFERENCES opc_company(id),
              risk_id TEXT REFERENCES opc_risks(id),
              objective_id TEXT REFERENCES corporate_objectives(id),
              title TEXT NOT NULL, description TEXT NOT NULL DEFAULT '',
              action_type TEXT NOT NULL CHECK(action_type IN ('CORRECTIVE','PREVENTIVE','CONTINGENCY')),
              assignee_type TEXT NOT NULL CHECK(assignee_type IN ('OWNER','AGENT','POSITION','ORG_UNIT')),
              assignee_id TEXT, due_date TEXT,
              status TEXT NOT NULL CHECK(status IN ('PROPOSED','APPROVED','IN_PROGRESS','COMPLETED','CANCELLED')),
              created_by TEXT NOT NULL, approved_by TEXT, completion_evidence_ref TEXT,
              created_at TEXT NOT NULL, updated_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_corrective_actions_status
              ON opc_corrective_actions(company_id,status,due_date);
            CREATE TABLE IF NOT EXISTS opc_delegations (
              id TEXT PRIMARY KEY, company_id TEXT NOT NULL REFERENCES opc_company(id),
              target_type TEXT NOT NULL CHECK(target_type IN ('AGENT','POSITION')),
              target_id TEXT NOT NULL, decision_type TEXT NOT NULL,
              resource_scope TEXT NOT NULL DEFAULT '*',
              limits_json TEXT NOT NULL, effective_from TEXT NOT NULL,
              effective_until TEXT, status TEXT NOT NULL
                CHECK(status IN ('ACTIVE','SUSPENDED','REVOKED')),
              reason TEXT NOT NULL, granted_by TEXT NOT NULL,
              created_at TEXT NOT NULL, updated_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_opc_delegations_lookup
              ON opc_delegations(company_id,target_type,target_id,decision_type,status);
            CREATE TABLE IF NOT EXISTS opc_budgets (
              id TEXT PRIMARY KEY, company_id TEXT NOT NULL REFERENCES opc_company(id),
              code TEXT NOT NULL, title TEXT NOT NULL, scope_type TEXT NOT NULL
                CHECK(scope_type IN ('COMPANY','ORG_UNIT','POSITION','AGENT','OBJECTIVE')),
              scope_id TEXT, period_start TEXT NOT NULL, period_end TEXT NOT NULL,
              currency TEXT NOT NULL, allocated_amount REAL NOT NULL CHECK(allocated_amount>0),
              status TEXT NOT NULL CHECK(status IN ('DRAFT','ACTIVE','CLOSED')),
              created_by TEXT NOT NULL, activated_by TEXT, created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL, UNIQUE(company_id,code)
            );
            CREATE INDEX IF NOT EXISTS idx_opc_budgets_scope
              ON opc_budgets(company_id,scope_type,scope_id,status,period_start,period_end);
            CREATE TABLE IF NOT EXISTS opc_budget_reservations (
              id TEXT PRIMARY KEY, budget_id TEXT NOT NULL REFERENCES opc_budgets(id),
              reference TEXT NOT NULL, description TEXT NOT NULL,
              amount REAL NOT NULL CHECK(amount>0), currency TEXT NOT NULL,
              status TEXT NOT NULL CHECK(status IN ('OPEN','PARTIALLY_USED','CONSUMED','RELEASED')),
              created_by TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
              UNIQUE(budget_id,reference)
            );
            CREATE INDEX IF NOT EXISTS idx_budget_reservations_status
              ON opc_budget_reservations(budget_id,status);
            CREATE TABLE IF NOT EXISTS opc_budget_expenses (
              id TEXT PRIMARY KEY, budget_id TEXT NOT NULL REFERENCES opc_budgets(id),
              reservation_id TEXT NOT NULL REFERENCES opc_budget_reservations(id),
              reference TEXT NOT NULL, description TEXT NOT NULL,
              amount REAL NOT NULL CHECK(amount>0), currency TEXT NOT NULL,
              evidence_ref TEXT NOT NULL, recorded_by TEXT NOT NULL, recorded_at TEXT NOT NULL,
              UNIQUE(budget_id,reference)
            );
            CREATE INDEX IF NOT EXISTS idx_budget_expenses_reservation
              ON opc_budget_expenses(reservation_id);

            CREATE TABLE IF NOT EXISTS opc_work_orders (
              id TEXT PRIMARY KEY,
              company_id TEXT NOT NULL REFERENCES opc_company(id),
              objective_id TEXT NOT NULL REFERENCES corporate_objectives(id),
              agent_id TEXT NOT NULL REFERENCES agents(id),
              position_id TEXT NOT NULL REFERENCES positions(id),
              contract_id TEXT NOT NULL REFERENCES agent_contracts(id),
              budget_id TEXT NOT NULL REFERENCES opc_budgets(id),
              title TEXT NOT NULL,
              scope_json TEXT NOT NULL,
              acceptance_criteria_json TEXT NOT NULL,
              decision_type TEXT NOT NULL,
              permission TEXT NOT NULL,
              resource TEXT NOT NULL,
              amount REAL NOT NULL CHECK(amount>0),
              currency TEXT NOT NULL,
              operation_id TEXT NOT NULL UNIQUE,
              payload_digest TEXT NOT NULL,
              status TEXT NOT NULL CHECK(status IN
                ('PROPOSED','AUTHORIZED','DISPATCHED','AWAITING_VERIFICATION',
                 'VERIFIED','REJECTED','ESCALATED','CANCELLED')),
              created_by TEXT NOT NULL,
              authorized_at TEXT,
              dispatched_at TEXT,
              submitted_at TEXT,
              verified_at TEXT,
              verifier_id TEXT,
              evidence_ref TEXT,
              verification_note TEXT,
              rejection_reason TEXT,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_opc_work_orders_agent_status
              ON opc_work_orders(agent_id,status,created_at);
            CREATE INDEX IF NOT EXISTS idx_opc_work_orders_objective
              ON opc_work_orders(objective_id,status);

            CREATE TABLE IF NOT EXISTS audit_events (
              id TEXT PRIMARY KEY, occurred_at TEXT NOT NULL, actor_id TEXT NOT NULL,
              action TEXT NOT NULL, resource_type TEXT NOT NULL, resource_id TEXT NOT NULL,
              decision TEXT NOT NULL, details_json TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_assignment_active
              ON agent_assignments(agent_id, ends_at);
            CREATE INDEX IF NOT EXISTS idx_grants_lookup
              ON permission_grants(agent_id, position_id, permission, revoked_at);
            CREATE INDEX IF NOT EXISTS idx_audit_resource
              ON audit_events(resource_type, resource_id, occurred_at);
            """)
            # Additive migration for databases created by OPC Foundation v1.
            approval_columns = {row[1] for row in c.execute("PRAGMA table_info(approvals)")}
            for column, definition in (
                ("operation_id", "TEXT"),
                ("payload_digest", "TEXT"),
                ("policy_version", "INTEGER NOT NULL DEFAULT 1"),
                ("expires_at", "TEXT"),
                ("consumed_at", "TEXT"),
            ):
                if column not in approval_columns:
                    c.execute(f"ALTER TABLE approvals ADD COLUMN {column} {definition}")
            c.execute("CREATE INDEX IF NOT EXISTS idx_approval_operation ON approvals(agent_id, permission, resource, operation_id, status)")
            action_columns = {row[1] for row in c.execute("PRAGMA table_info(opc_corrective_actions)")}
            if "deviation_id" not in action_columns:
                c.execute("ALTER TABLE opc_corrective_actions ADD COLUMN deviation_id TEXT REFERENCES opc_objective_deviations(id)")
            c.execute("CREATE INDEX IF NOT EXISTS idx_corrective_actions_deviation ON opc_corrective_actions(deviation_id,status)")
            c.execute("PRAGMA user_version = 10")

    def _audit(self, c: sqlite3.Connection, actor: str, action: str,
               resource_type: str, resource_id: str, decision: str,
               details: dict[str, Any] | None = None) -> None:
        c.execute(
            """INSERT INTO audit_events
            (id,occurred_at,actor_id,action,resource_type,resource_id,decision,details_json)
            VALUES(?,?,?,?,?,?,?,?)""",
            (_id(), _now(), actor, action, resource_type, resource_id,
             decision, json.dumps(details or {}, sort_keys=True)),
        )

    def create_budget(
        self, code: str, title: str, scope_type: str, scope_id: str | None, *,
        period_start: str, period_end: str, allocated_amount: float,
        currency: str, created_by: str,
    ) -> str:
        """Create a draft allocation. It is not spendable until owner activation."""
        code, title = _required(code, "code"), _required(title, "title")
        scope_type = _required(scope_type, "scope_type").upper()
        currency = _required(currency, "currency").upper()
        created_by = _required(created_by, "created_by")
        if scope_type not in {"COMPANY", "ORG_UNIT", "POSITION", "AGENT", "OBJECTIVE"}:
            raise ValidationError("invalid budget scope_type")
        if scope_type == "COMPANY":
            if scope_id is not None:
                raise ValidationError("COMPANY budget scope_id must be None")
        else:
            scope_id = _required(scope_id or "", "scope_id")
        if len(currency) != 3:
            raise ValidationError("currency must be an ISO alpha-3 code")
        for field, value in (("period_start", period_start), ("period_end", period_end)):
            try:
                datetime.fromisoformat(value)
            except (TypeError, ValueError) as exc:
                raise ValidationError(f"{field} must be an ISO date or timestamp") from exc
        if period_end < period_start:
            raise ValidationError("period_end must not precede period_start")
        if (isinstance(allocated_amount, bool) or not isinstance(allocated_amount, (int, float))
                or not math.isfinite(allocated_amount) or allocated_amount <= 0):
            raise ValidationError("allocated_amount must be a finite positive number")
        with self._tx() as c:
            company = c.execute("SELECT id,currency FROM opc_company LIMIT 1").fetchone()
            if not company:
                raise NotFoundError("Create the OPC company first")
            if currency != company["currency"]:
                raise ValidationError("budget currency must match the company's base currency")
            entity_tables = {
                "ORG_UNIT": ("org_units", "id"),
                "POSITION": ("positions", "id"),
                "AGENT": ("agents", "id"),
                "OBJECTIVE": ("corporate_objectives", "id"),
            }
            if scope_type != "COMPANY":
                table, key_column = entity_tables[scope_type]
                entity = c.execute(
                    f"SELECT 1 FROM {table} WHERE {key_column}=? AND company_id=?",
                    (scope_id, company["id"]),
                ).fetchone()
                if not entity:
                    raise NotFoundError("budget scope entity not found in this company")
            key, now = _id(), _now()
            try:
                c.execute("""INSERT INTO opc_budgets
                    (id,company_id,code,title,scope_type,scope_id,period_start,period_end,
                     currency,allocated_amount,status,created_by,created_at,updated_at)
                    VALUES(?,?,?,?,?,?,?,?,?,?,'DRAFT',?,?,?)""",
                    (key, company["id"], code, title, scope_type, scope_id,
                     period_start, period_end, currency, allocated_amount, created_by, now, now))
            except sqlite3.IntegrityError as exc:
                raise ConflictError(f"budget code already exists: {code}") from exc
            self._audit(c, created_by, "budget.created", "budget", key, "ALLOW",
                        {"scope_type": scope_type, "scope_id": scope_id,
                         "allocated_amount": allocated_amount, "currency": currency})
            return key

    def activate_budget(self, budget_id: str, *, activated_by: str) -> None:
        activated_by = _required(activated_by, "activated_by")
        with self._tx() as c:
            owner = c.execute("SELECT id FROM opc_owner LIMIT 1").fetchone()
            row = c.execute("SELECT status FROM opc_budgets WHERE id=?", (budget_id,)).fetchone()
            if not row:
                raise NotFoundError("budget not found")
            if not owner or activated_by != owner["id"]:
                raise ValidationError("only the registered owner may activate a budget")
            if row["status"] != "DRAFT":
                raise ConflictError("only draft budgets can be activated")
            c.execute("UPDATE opc_budgets SET status='ACTIVE',activated_by=?,updated_at=? WHERE id=?",
                      (activated_by, _now(), budget_id))
            self._audit(c, activated_by, "budget.activated", "budget", budget_id, "ALLOW")

    def close_budget(self, budget_id: str, *, closed_by: str, reason: str) -> None:
        closed_by, reason = _required(closed_by, "closed_by"), _required(reason, "reason")
        with self._tx() as c:
            owner = c.execute("SELECT id FROM opc_owner LIMIT 1").fetchone()
            row = c.execute("SELECT status FROM opc_budgets WHERE id=?", (budget_id,)).fetchone()
            if not row:
                raise NotFoundError("budget not found")
            if not owner or closed_by != owner["id"]:
                raise ValidationError("only the registered owner may close a budget")
            if row["status"] != "ACTIVE":
                raise ConflictError("only active budgets can be closed")
            open_reservations = c.execute("""SELECT COUNT(*) FROM opc_budget_reservations
                WHERE budget_id=? AND status IN ('OPEN','PARTIALLY_USED')""", (budget_id,)).fetchone()[0]
            if open_reservations:
                raise ConflictError("release or consume all reservations before closing the budget")
            c.execute("UPDATE opc_budgets SET status='CLOSED',updated_at=? WHERE id=?",
                      (_now(), budget_id))
            self._audit(c, closed_by, "budget.closed", "budget", budget_id, "ALLOW",
                        {"reason": reason})

    def reserve_budget(
        self, budget_id: str, reference: str, description: str, amount: float, *,
        currency: str, reserved_by: str,
    ) -> str:
        """Reserve budget capacity; this does not place an order or release payment."""
        reference, description = _required(reference, "reference"), _required(description, "description")
        currency, reserved_by = _required(currency, "currency").upper(), _required(reserved_by, "reserved_by")
        if isinstance(amount, bool) or not isinstance(amount, (int, float)) or not math.isfinite(amount) or amount <= 0:
            raise ValidationError("reservation amount must be a finite positive number")
        with self._tx() as c:
            budget = c.execute("SELECT * FROM opc_budgets WHERE id=?", (budget_id,)).fetchone()
            if not budget:
                raise NotFoundError("budget not found")
            if budget["status"] != "ACTIVE":
                raise ValidationError("budget must be active before reserving funds")
            if currency != budget["currency"]:
                raise ValidationError("reservation currency must match budget currency")
            spent = c.execute("SELECT COALESCE(SUM(amount),0) FROM opc_budget_expenses WHERE budget_id=?",
                              (budget_id,)).fetchone()[0]
            reserved = c.execute("""SELECT COALESCE(SUM(amount),0) FROM opc_budget_reservations
                WHERE budget_id=? AND status IN ('OPEN','PARTIALLY_USED')""", (budget_id,)).fetchone()[0]
            available = budget["allocated_amount"] - spent - reserved
            if amount > available + 1e-9:
                raise ValidationError("reservation exceeds available budget")
            key, now = _id(), _now()
            try:
                c.execute("""INSERT INTO opc_budget_reservations
                    (id,budget_id,reference,description,amount,currency,status,created_by,created_at,updated_at)
                    VALUES(?,?,?,?,?,?,'OPEN',?,?,?)""",
                    (key, budget_id, reference, description, amount, currency, reserved_by, now, now))
            except sqlite3.IntegrityError as exc:
                raise ConflictError("reservation reference already exists in this budget") from exc
            self._audit(c, reserved_by, "budget.reserved", "budget_reservation", key, "ALLOW",
                        {"amount": amount, "currency": currency, "available_after": available - amount})
            return key

    def record_budget_expense(
        self, reservation_id: str, reference: str, description: str,
        amount: float, *, evidence_ref: str, recorded_by: str,
    ) -> str:
        """Record evidenced expenditure against a reservation; never performs payment."""
        reference, description = _required(reference, "reference"), _required(description, "description")
        evidence_ref, recorded_by = _required(evidence_ref, "evidence_ref"), _required(recorded_by, "recorded_by")
        if isinstance(amount, bool) or not isinstance(amount, (int, float)) or not math.isfinite(amount) or amount <= 0:
            raise ValidationError("expense amount must be a finite positive number")
        with self._tx() as c:
            reservation = c.execute("""SELECT r.*,b.status AS budget_status
                FROM opc_budget_reservations r JOIN opc_budgets b ON b.id=r.budget_id
                WHERE r.id=?""", (reservation_id,)).fetchone()
            if not reservation:
                raise NotFoundError("budget reservation not found")
            if reservation["budget_status"] != "ACTIVE" or reservation["status"] not in {"OPEN","PARTIALLY_USED"}:
                raise ValidationError("reservation is not available for expense recording")
            used = c.execute("SELECT COALESCE(SUM(amount),0) FROM opc_budget_expenses WHERE reservation_id=?",
                             (reservation_id,)).fetchone()[0]
            remaining = reservation["amount"] - used
            if amount > remaining + 1e-9:
                raise ValidationError("expense exceeds remaining reservation")
            key, now = _id(), _now()
            try:
                c.execute("""INSERT INTO opc_budget_expenses
                    (id,budget_id,reservation_id,reference,description,amount,currency,
                     evidence_ref,recorded_by,recorded_at)
                    VALUES(?,?,?,?,?,?,?,?,?,?)""",
                    (key, reservation["budget_id"], reservation_id, reference, description,
                     amount, reservation["currency"], evidence_ref, recorded_by, now))
            except sqlite3.IntegrityError as exc:
                raise ConflictError("expense reference already exists in this budget") from exc
            new_used = used + amount
            new_status = "CONSUMED" if new_used >= reservation["amount"] - 1e-9 else "PARTIALLY_USED"
            c.execute("UPDATE opc_budget_reservations SET status=?,updated_at=? WHERE id=?",
                      (new_status, now, reservation_id))
            self._audit(c, recorded_by, "budget.expense_recorded", "budget_expense", key,
                        "ALLOW", {"reservation_id": reservation_id, "amount": amount,
                                  "currency": reservation["currency"], "evidence_ref": evidence_ref})
            return key

    def release_budget_reservation(
        self, reservation_id: str, *, released_by: str, reason: str,
    ) -> None:
        released_by, reason = _required(released_by, "released_by"), _required(reason, "reason")
        with self._tx() as c:
            row = c.execute("SELECT status FROM opc_budget_reservations WHERE id=?",
                            (reservation_id,)).fetchone()
            if not row:
                raise NotFoundError("budget reservation not found")
            if row["status"] not in {"OPEN","PARTIALLY_USED"}:
                raise ConflictError("reservation has no releasable balance")
            c.execute("UPDATE opc_budget_reservations SET status='RELEASED',updated_at=? WHERE id=?",
                      (_now(), reservation_id))
            self._audit(c, released_by, "budget.reservation_released", "budget_reservation",
                        reservation_id, "ALLOW", {"reason": reason})

    def get_budget_summary(self, budget_id: str) -> dict[str, Any]:
        with self._read() as c:
            budget = c.execute("SELECT * FROM opc_budgets WHERE id=?", (budget_id,)).fetchone()
            if not budget:
                raise NotFoundError("budget not found")
            spent = c.execute("SELECT COALESCE(SUM(amount),0) FROM opc_budget_expenses WHERE budget_id=?",
                              (budget_id,)).fetchone()[0]
            reserved = c.execute("""SELECT COALESCE(SUM(r.amount),0) -
                COALESCE((SELECT SUM(e.amount) FROM opc_budget_expenses e
                          JOIN opc_budget_reservations r2 ON r2.id=e.reservation_id
                          WHERE r2.budget_id=? AND r2.status IN ('OPEN','PARTIALLY_USED')),0)
                FROM opc_budget_reservations r
                WHERE r.budget_id=? AND r.status IN ('OPEN','PARTIALLY_USED')""",
                (budget_id,budget_id)).fetchone()[0]
            available = budget["allocated_amount"] - spent - reserved
            return {"budget": dict(budget), "spent": spent, "reserved_remaining": reserved,
                    "available": available, "currency": budget["currency"],
                    "utilization_ratio": spent / budget["allocated_amount"]}

    def evaluate_governed_operation(
        self, agent_id: str, decision_type: str, permission: str, resource: str, *,
        amount: float, currency: str, budget_id: str,
        operation_id: str | None = None, payload_digest: str | None = None,
    ) -> dict[str, Any]:
        """Evaluate OPC governance gates without executing or reserving anything.

        A single human owner retains legal authority. Agents operate only within
        explicit mandates, delegations, budgets and technical permission grants.
        """
        if isinstance(amount, bool) or not isinstance(amount, (int, float)) or not math.isfinite(amount) or amount <= 0:
            raise ValidationError("amount must be a finite positive number")
        currency = _required(currency, "currency").upper()
        budget_id = _required(budget_id, "budget_id")
        delegation = self.evaluate_delegated_decision(
            agent_id, decision_type, resource, amount=amount, currency=currency,
        )
        permission_result = self.authorize(
            agent_id, permission, resource,
            operation_id=operation_id, payload_digest=payload_digest,
        )
        with self._read() as c:
            budget = c.execute("SELECT * FROM opc_budgets WHERE id=?", (budget_id,)).fetchone()
            if not budget:
                raise NotFoundError("budget not found")
            agent = c.execute("SELECT company_id FROM agents WHERE id=?", (agent_id,)).fetchone()
            if not agent or agent["company_id"] != budget["company_id"]:
                budget_result = {"decision": "DENY", "reason": "budget_company_mismatch"}
            elif budget["status"] != "ACTIVE":
                budget_result = {"decision": "DENY", "reason": "budget_not_active"}
            elif currency != budget["currency"]:
                budget_result = {"decision": "DENY", "reason": "budget_currency_mismatch"}
            else:
                today = datetime.now(timezone.utc).date().isoformat()
                start = budget["period_start"][:10]
                end = budget["period_end"][:10]
                if not start <= today <= end:
                    budget_result = {"decision": "DENY", "reason": "budget_outside_valid_period"}
                else:
                    assignments = c.execute("""SELECT p.id,p.org_unit_id FROM agent_assignments a
                        JOIN positions p ON p.id=a.position_id AND p.active=1
                        WHERE a.agent_id=? AND a.ends_at IS NULL""", (agent_id,)).fetchall()
                    applicable = budget["scope_type"] == "COMPANY"
                    if budget["scope_type"] == "AGENT":
                        applicable = budget["scope_id"] == agent_id
                    elif budget["scope_type"] == "POSITION":
                        applicable = any(x["id"] == budget["scope_id"] for x in assignments)
                    elif budget["scope_type"] == "ORG_UNIT":
                        applicable = any(x["org_unit_id"] == budget["scope_id"] for x in assignments)
                    elif budget["scope_type"] == "OBJECTIVE":
                        objective = c.execute("""SELECT 1 FROM corporate_objectives
                            WHERE id=? AND responsible_id=?""",
                            (budget["scope_id"], agent_id)).fetchone()
                        applicable = bool(objective)
                    if not applicable:
                        budget_result = {"decision": "DENY", "reason": "budget_scope_mismatch"}
                    else:
                        spent = c.execute("SELECT COALESCE(SUM(amount),0) FROM opc_budget_expenses WHERE budget_id=?",
                                          (budget_id,)).fetchone()[0]
                        reserved = c.execute("""SELECT COALESCE(SUM(r.amount),0) -
                            COALESCE((SELECT SUM(e.amount) FROM opc_budget_expenses e
                              JOIN opc_budget_reservations r2 ON r2.id=e.reservation_id
                              WHERE r2.budget_id=? AND r2.status IN ('OPEN','PARTIALLY_USED')),0)
                            FROM opc_budget_reservations r
                            WHERE r.budget_id=? AND r.status IN ('OPEN','PARTIALLY_USED')""",
                            (budget_id,budget_id)).fetchone()[0]
                        available = budget["allocated_amount"] - spent - reserved
                        if amount > available + 1e-9:
                            budget_result = {"decision": "DENY", "reason": "insufficient_budget",
                                             "available": available}
                        else:
                            budget_result = {"decision": "ALLOW", "reason": "budget_capacity_available",
                                             "available": available}
        gates = {
            "delegation": delegation["decision"],
            "permission": permission_result["decision"],
            "budget": budget_result["decision"],
        }
        overall = "ALLOW" if all(value == "ALLOW" for value in gates.values()) else "DENY"
        return {
            "decision": overall,
            "reason": "all_governance_gates_satisfied" if overall == "ALLOW" else "one_or_more_governance_gates_denied",
            "gates": gates,
            "delegation": delegation,
            "permission": permission_result,
            "budget": budget_result,
            "execution_performed": False,
            "reservation_created": False,
            "owner_authority_retained": True,
        }


    def create_work_order(
        self, objective_id: str, agent_id: str, position_id: str, contract_id: str,
        budget_id: str, title: str, scope: dict[str, Any],
        acceptance_criteria: list[str], decision_type: str, permission: str,
        resource: str, amount: float, currency: str, operation_id: str,
        payload_digest: str, *, created_by: str,
    ) -> str:
        """Register governed work; this does not authorize or execute it."""
        title = _required(title, "title")
        created_by = _required(created_by, "created_by")
        decision_type = _required(decision_type, "decision_type").upper()
        permission = _required(permission, "permission")
        resource = _required(resource, "resource")
        operation_id = _required(operation_id, "operation_id")
        payload_digest = _required(payload_digest, "payload_digest")
        currency = _required(currency, "currency").upper()
        if not isinstance(scope, dict) or not scope:
            raise ValidationError("scope must be a non-empty object")
        if not isinstance(acceptance_criteria, list) or not acceptance_criteria:
            raise ValidationError("acceptance_criteria must be a non-empty list")
        if any(not isinstance(x, str) or not x.strip() for x in acceptance_criteria):
            raise ValidationError("acceptance criteria must be non-empty strings")
        if isinstance(amount, bool) or not isinstance(amount, (int, float)) or not math.isfinite(amount) or amount <= 0:
            raise ValidationError("amount must be a finite positive number")
        with self._tx() as c:
            objective = c.execute(
                "SELECT company_id,status FROM corporate_objectives WHERE id=?",
                (objective_id,),
            ).fetchone()
            agent = c.execute(
                "SELECT company_id,status FROM agents WHERE id=?", (agent_id,)
            ).fetchone()
            assignment = c.execute("""SELECT 1 FROM agent_assignments
                WHERE agent_id=? AND position_id=? AND ends_at IS NULL""",
                (agent_id, position_id)).fetchone()
            contract = c.execute("""SELECT 1 FROM agent_contracts
                WHERE id=? AND agent_id=? AND position_id=? AND status='ACTIVE'
                AND (ends_at IS NULL OR ends_at>?)""",
                (contract_id, agent_id, position_id, _now())).fetchone()
            budget = c.execute(
                "SELECT company_id,currency FROM opc_budgets WHERE id=?", (budget_id,)
            ).fetchone()
            if not objective or objective["status"] != "ACTIVE":
                raise ValidationError("work order requires an active objective")
            if not agent or agent["status"] != "ACTIVE" or not assignment or not contract:
                raise ValidationError("work order requires an active agent, assignment and mandate")
            if not budget or budget["company_id"] != objective["company_id"]:
                raise ValidationError("budget and objective must belong to the same company")
            if agent["company_id"] != objective["company_id"] or currency != budget["currency"]:
                raise ValidationError("agent, objective and budget company/currency must match")
            key, now = _id(), _now()
            c.execute("""INSERT INTO opc_work_orders
                (id,company_id,objective_id,agent_id,position_id,contract_id,budget_id,
                 title,scope_json,acceptance_criteria_json,decision_type,permission,
                 resource,amount,currency,operation_id,payload_digest,status,created_by,
                 created_at,updated_at)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'PROPOSED',?,?,?)""",
                (key, objective["company_id"], objective_id, agent_id, position_id,
                 contract_id, budget_id, title,
                 json.dumps(scope, ensure_ascii=False, sort_keys=True),
                 json.dumps(acceptance_criteria, ensure_ascii=False),
                 decision_type, permission, resource, amount, currency,
                 operation_id, payload_digest, created_by, now, now))
            self._audit(c, created_by, "work_order.created", "work_order", key,
                        "ALLOW", {"objective_id": objective_id, "agent_id": agent_id,
                                  "operation_id": operation_id})
            return key

    def authorize_work_order(self, work_order_id: str, *, authorized_by: str) -> dict[str, Any]:
        """Evaluate current gates and mark a work order pre-authorized, not dispatched."""
        authorized_by = _required(authorized_by, "authorized_by")
        with self._read() as c:
            row = c.execute("SELECT * FROM opc_work_orders WHERE id=?", (work_order_id,)).fetchone()
            if not row:
                raise NotFoundError("work order not found")
            if row["status"] != "PROPOSED":
                raise ConflictError("only proposed work orders can be authorized")
            data = dict(row)
        result = self.evaluate_governed_operation(
            data["agent_id"], data["decision_type"], data["permission"], data["resource"],
            amount=data["amount"], currency=data["currency"], budget_id=data["budget_id"],
            operation_id=data["operation_id"], payload_digest=data["payload_digest"],
        )
        if result["decision"] != "ALLOW":
            return {"work_order_id": work_order_id, "status": "PROPOSED",
                    "authorized": False, "governance": result}
        with self._tx() as c:
            current = c.execute("SELECT status FROM opc_work_orders WHERE id=?",
                                (work_order_id,)).fetchone()
            if not current or current["status"] != "PROPOSED":
                raise ConflictError("work order changed during authorization")
            now = _now()
            c.execute("""UPDATE opc_work_orders SET status='AUTHORIZED',
                authorized_at=?,updated_at=? WHERE id=?""", (now, now, work_order_id))
            self._audit(c, authorized_by, "work_order.authorized", "work_order",
                        work_order_id, "ALLOW",
                        {"note": "pre-authorization only; re-evaluation required at dispatch"})
        return {"work_order_id": work_order_id, "status": "AUTHORIZED",
                "authorized": True, "dispatch_recheck_required": True,
                "governance": result}

    def record_work_order_dispatch(self, work_order_id: str, *, cayu_operation_id: str) -> None:
        """Record a CAYU dispatch receipt; caller authentication is an API responsibility."""
        cayu_operation_id = _required(cayu_operation_id, "cayu_operation_id")
        with self._tx() as c:
            row = c.execute("SELECT status,operation_id FROM opc_work_orders WHERE id=?",
                            (work_order_id,)).fetchone()
            if not row:
                raise NotFoundError("work order not found")
            if row["status"] != "AUTHORIZED" or row["operation_id"] != cayu_operation_id:
                raise ConflictError("dispatch requires matching authorized operation")
            now = _now()
            c.execute("""UPDATE opc_work_orders SET status='DISPATCHED',
                dispatched_at=?,updated_at=? WHERE id=?""", (now, now, work_order_id))
            self._audit(c, "CAYU", "work_order.dispatched", "work_order",
                        work_order_id, "ALLOW", {"operation_id": cayu_operation_id})

    def submit_work_order_result(
        self, work_order_id: str, *, agent_id: str, evidence_ref: str,
    ) -> None:
        """Submit output for independent verification; agent claims are not acceptance."""
        evidence_ref = _required(evidence_ref, "evidence_ref")
        with self._tx() as c:
            row = c.execute("SELECT agent_id,status FROM opc_work_orders WHERE id=?",
                            (work_order_id,)).fetchone()
            if not row:
                raise NotFoundError("work order not found")
            if row["agent_id"] != agent_id or row["status"] != "DISPATCHED":
                raise ConflictError("only the assigned agent may submit a dispatched work order")
            now = _now()
            c.execute("""UPDATE opc_work_orders SET status='AWAITING_VERIFICATION',
                evidence_ref=?,submitted_at=?,updated_at=? WHERE id=?""",
                (evidence_ref, now, now, work_order_id))
            self._audit(c, agent_id, "work_order.result_submitted", "work_order",
                        work_order_id, "ALLOW", {"evidence_ref": evidence_ref})

    def verify_work_order(
        self, work_order_id: str, *, verifier_id: str, accepted: bool,
        note: str,
    ) -> None:
        """Accept or reject submitted work; the verifier must not be its executor."""
        verifier_id = _required(verifier_id, "verifier_id")
        note = _required(note, "note")
        if not isinstance(accepted, bool):
            raise ValidationError("accepted must be boolean")
        with self._tx() as c:
            row = c.execute("SELECT agent_id,status FROM opc_work_orders WHERE id=?",
                            (work_order_id,)).fetchone()
            if not row:
                raise NotFoundError("work order not found")
            if row["status"] != "AWAITING_VERIFICATION":
                raise ConflictError("work order is not awaiting verification")
            if verifier_id == row["agent_id"]:
                raise ValidationError("executor cannot verify its own work")
            now = _now()
            status = "VERIFIED" if accepted else "REJECTED"
            c.execute("""UPDATE opc_work_orders SET status=?,verifier_id=?,
                verified_at=?,verification_note=?,rejection_reason=?,updated_at=? WHERE id=?""",
                (status, verifier_id, now, note, None if accepted else note, now, work_order_id))
            self._audit(c, verifier_id, "work_order.verified" if accepted else
                        "work_order.rejected", "work_order", work_order_id,
                        "ALLOW" if accepted else "DENY", {"note": note})

    def escalate_work_order(self, work_order_id: str, *, requested_by: str, reason: str) -> None:
        requested_by, reason = _required(requested_by, "requested_by"), _required(reason, "reason")
        with self._tx() as c:
            row = c.execute("SELECT status FROM opc_work_orders WHERE id=?",
                            (work_order_id,)).fetchone()
            if not row:
                raise NotFoundError("work order not found")
            if row["status"] in {"VERIFIED", "REJECTED", "CANCELLED", "ESCALATED"}:
                raise ConflictError("work order cannot be escalated from its current state")
            now = _now()
            c.execute("UPDATE opc_work_orders SET status='ESCALATED',verification_note=?,updated_at=? WHERE id=?",
                      (reason, now, work_order_id))
            self._audit(c, requested_by, "work_order.escalated", "work_order",
                        work_order_id, "REQUIRES_APPROVAL", {"reason": reason})

    def list_work_orders(
        self, *, status: str | None = None, objective_id: str | None = None,
        agent_id: str | None = None, limit: int = 100,
    ) -> list[dict[str, Any]]:
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 1000:
            raise ValidationError("limit must be between 1 and 1000")
        clauses, params = [], []
        if status:
            clauses.append("status=?")
            params.append(_required(status, "status").upper())
        if objective_id:
            clauses.append("objective_id=?")
            params.append(objective_id)
        if agent_id:
            clauses.append("agent_id=?")
            params.append(agent_id)
        sql = "SELECT * FROM opc_work_orders"
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY created_at DESC LIMIT ?"
        params.append(limit)
        with self._read() as c:
            return [dict(row) for row in c.execute(sql, params).fetchall()]

    OWNER_RESERVED_DECISIONS = {
        "COMPANY_OWNERSHIP", "LEGAL_COMMITMENT", "CONTRACT_SIGNING",
        "BANK_ACCOUNT_ADMIN", "PAYMENT_RELEASE", "COMPANY_ADMINISTRATION",
        "UNBOUNDED_SPEND",
    }

    def grant_delegation(
        self, decision_type: str, *, target_type: str, target_id: str,
        resource_scope: str = "*", limits: dict[str, Any] | None = None,
        effective_from: str | None = None, effective_until: str | None = None,
        granted_by: str, reason: str,
    ) -> str:
        """Record bounded decision authority; this never grants execution permission."""
        decision_type = _required(decision_type, "decision_type").upper()
        target_type = _required(target_type, "target_type").upper()
        target_id = _required(target_id, "target_id")
        resource_scope = _required(resource_scope, "resource_scope")
        granted_by = _required(granted_by, "granted_by")
        reason = _required(reason, "reason")
        if target_type not in {"AGENT", "POSITION"}:
            raise ValidationError("target_type must be AGENT or POSITION")
        if decision_type in self.OWNER_RESERVED_DECISIONS:
            raise ValidationError("decision type is reserved to the company owner")
        limits = {} if limits is None else limits
        if not isinstance(limits, dict):
            raise ValidationError("limits must be an object")
        if set(limits) - {"max_amount", "currency"}:
            raise ValidationError("unsupported delegation limit; only max_amount and currency are supported")
        if ("max_amount" in limits) != ("currency" in limits):
            raise ValidationError("max_amount and currency must be supplied together")
        normalized_limits: dict[str, Any] = {}
        if "max_amount" in limits:
            amount = limits["max_amount"]
            currency = _required(limits["currency"], "currency").upper()
            if (isinstance(amount, bool) or not isinstance(amount, (int, float))
                    or not math.isfinite(amount) or amount < 0):
                raise ValidationError("max_amount must be a finite non-negative number")
            if len(currency) != 3:
                raise ValidationError("currency must be an ISO alpha-3 code")
            normalized_limits = {"max_amount": amount, "currency": currency}
        def normalized_timestamp(value: str, field: str) -> str:
            try:
                parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            except (TypeError, ValueError) as exc:
                raise ValidationError(f"{field} must be an ISO-8601 timestamp") from exc
            if parsed.tzinfo is None:
                raise ValidationError(f"{field} must include a timezone")
            return parsed.astimezone(timezone.utc).isoformat()

        effective_from = normalized_timestamp(effective_from or _now(), "effective_from")
        if effective_until is not None:
            effective_until = normalized_timestamp(effective_until, "effective_until")
            if effective_until <= effective_from:
                raise ValidationError("effective_until must be later than effective_from")
        with self._tx() as c:
            company = c.execute("SELECT id,currency FROM opc_company LIMIT 1").fetchone()
            if not company:
                raise NotFoundError("Create the OPC company first")
            if target_type == "AGENT":
                target = c.execute("SELECT company_id FROM agents WHERE id=?", (target_id,)).fetchone()
            else:
                target = c.execute("SELECT company_id FROM positions WHERE id=?", (target_id,)).fetchone()
            if not target or target["company_id"] != company["id"]:
                raise NotFoundError("delegation target not found in this company")
            if normalized_limits and normalized_limits["currency"] != company["currency"]:
                raise ValidationError("delegation currency must match the company's base currency")
            key, now = _id(), _now()
            c.execute("""INSERT INTO opc_delegations
                (id,company_id,target_type,target_id,decision_type,resource_scope,
                 limits_json,effective_from,effective_until,status,reason,granted_by,
                 created_at,updated_at)
                VALUES(?,?,?,?,?,?,?,?,?,'ACTIVE',?,?,?,?)""",
                (key, company["id"], target_type, target_id, decision_type,
                 resource_scope, json.dumps(normalized_limits, sort_keys=True),
                 effective_from, effective_until, reason, granted_by, now, now))
            self._audit(c, granted_by, "delegation.granted", "delegation", key,
                        "ALLOW", {"target_type": target_type, "target_id": target_id,
                                  "decision_type": decision_type, "resource_scope": resource_scope,
                                  "limits": normalized_limits})
            return key

    def set_delegation_status(
        self, delegation_id: str, status: str, *, changed_by: str, reason: str,
    ) -> None:
        status = _required(status, "status").upper()
        changed_by, reason = _required(changed_by, "changed_by"), _required(reason, "reason")
        if status not in {"SUSPENDED", "REVOKED", "ACTIVE"}:
            raise ValidationError("invalid delegation status")
        with self._tx() as c:
            row = c.execute("SELECT status FROM opc_delegations WHERE id=?", (delegation_id,)).fetchone()
            if not row:
                raise NotFoundError("delegation not found")
            if row["status"] == "REVOKED":
                raise ConflictError("revoked delegation is terminal")
            if row["status"] == status:
                raise ConflictError("delegation already has this status")
            c.execute("UPDATE opc_delegations SET status=?,updated_at=? WHERE id=?",
                      (status, _now(), delegation_id))
            self._audit(c, changed_by, "delegation.status_changed", "delegation",
                        delegation_id, "ALLOW", {"from": row["status"], "to": status,
                                                 "reason": reason})

    def evaluate_delegated_decision(
        self, agent_id: str, decision_type: str, resource: str, *,
        amount: float | None = None, currency: str | None = None,
    ) -> dict[str, Any]:
        """Evaluate delegated decision authority only; execution permission is checked separately."""
        decision_type = _required(decision_type, "decision_type").upper()
        resource = _required(resource, "resource")
        if decision_type in self.OWNER_RESERVED_DECISIONS:
            return {"decision": "DENY", "reason": "owner_reserved_decision",
                    "agent_id": agent_id, "decision_type": decision_type, "delegation_id": None}
        if (amount is None) != (currency is None):
            raise ValidationError("amount and currency must be supplied together")
        if amount is not None and (
            isinstance(amount, bool) or not isinstance(amount, (int, float))
            or not math.isfinite(amount) or amount < 0
        ):
            raise ValidationError("amount must be a finite non-negative number")
        if currency is not None:
            currency = _required(currency, "currency").upper()
            if len(currency) != 3:
                raise ValidationError("currency must be an ISO alpha-3 code")
        with self._tx() as c:
            agent = c.execute("SELECT company_id,status FROM agents WHERE id=?", (agent_id,)).fetchone()
            if not agent or agent["status"] != "ACTIVE":
                decision, reason, selected = "DENY", "agent_missing_or_inactive", None
            else:
                assignments = c.execute("""SELECT p.id FROM agent_assignments a
                    JOIN positions p ON p.id=a.position_id AND p.active=1
                    WHERE a.agent_id=? AND a.ends_at IS NULL""", (agent_id,)).fetchall()
                active_contracts = []
                for assignment in assignments:
                    contract = c.execute("""SELECT id FROM agent_contracts
                        WHERE agent_id=? AND position_id=? AND status='ACTIVE'
                        AND (ends_at IS NULL OR ends_at>?)""",
                        (agent_id, assignment["id"], _now())).fetchone()
                    if contract:
                        active_contracts.append(assignment["id"])
                if not active_contracts:
                    decision, reason, selected = "DENY", "active_assignment_and_contract_required", None
                else:
                    clauses = ["company_id=?", "decision_type=?", "status='ACTIVE'",
                               "effective_from<=?", "(effective_until IS NULL OR effective_until>?)",
                               "(resource_scope='*' OR resource_scope=?)",
                               "((target_type='AGENT' AND target_id=?)"]
                    params: list[Any] = [agent["company_id"], decision_type, _now(), _now(),
                                         resource, agent_id]
                    if active_contracts:
                        clauses.append(" OR (target_type='POSITION' AND target_id IN (" +
                                       ",".join("?" for _ in active_contracts) + "))")
                        params.extend(active_contracts)
                    clauses.append(")")
                    rows = c.execute("SELECT * FROM opc_delegations WHERE " + " AND ".join(clauses),
                                     params).fetchall()
                    if len(rows) != 1:
                        decision = "DENY"
                        reason = "no_matching_delegation" if not rows else "ambiguous_delegations"
                        selected = None
                    else:
                        selected = rows[0]
                        limits = json.loads(selected["limits_json"])
                        if "max_amount" in limits:
                            if amount is None or currency is None:
                                decision, reason = "DENY", "amount_and_currency_required"
                            elif currency != limits["currency"]:
                                decision, reason = "DENY", "currency_mismatch"
                            elif amount > limits["max_amount"]:
                                decision, reason = "DENY", "delegated_amount_limit_exceeded"
                            else:
                                decision, reason = "ALLOW", "delegation_limit_satisfied"
                        else:
                            decision, reason = "ALLOW", "active_delegation_matches"
            self._audit(c, agent_id, "delegation.evaluated", "decision",
                        resource, decision, {"decision_type": decision_type, "reason": reason})
            return {"decision": decision, "reason": reason, "agent_id": agent_id,
                    "decision_type": decision_type, "resource": resource,
                    "delegation_id": selected["id"] if selected else None}

    def create_company(self, legal_name: str, owner_name: str, *,
                       country_code: str = "PE", currency: str = "PEN",
                       legal_identifier_ref: str | None = None) -> dict[str, str]:
        legal_name = _required(legal_name, "legal_name")
        owner_name = _required(owner_name, "owner_name")
        country_code = _required(country_code, "country_code").upper()
        currency = _required(currency, "currency").upper()
        if len(country_code) != 2 or len(currency) != 3:
            raise ValidationError("country_code must be ISO alpha-2 and currency ISO alpha-3")
        company_id, owner_id = _id(), _id()
        with self._tx() as c:
            if c.execute("SELECT 1 FROM opc_company").fetchone():
                raise ConflictError("This SCC instance supports exactly one OPC company")
            c.execute("INSERT INTO opc_company VALUES(?,?,?,?,?)",
                      (company_id, legal_name, country_code, currency, _now()))
            c.execute("INSERT INTO opc_owner VALUES(?,?,?,?,?)",
                      (owner_id, company_id, owner_name, legal_identifier_ref, _now()))
            self._audit(c, owner_id, "company.created", "company", company_id, "ALLOW")
        return {"company_id": company_id, "owner_id": owner_id}

    def create_org_unit(self, name: str, *, parent_id: str | None = None) -> str:
        name = _required(name, "name")
        with self._tx() as c:
            company = c.execute("SELECT id FROM opc_company").fetchone()
            if not company:
                raise NotFoundError("Create the OPC company first")
            if parent_id and not c.execute(
                "SELECT 1 FROM org_units WHERE id=? AND company_id=?",
                (parent_id, company["id"]),
            ).fetchone():
                raise NotFoundError("parent org unit not found in this company")
            duplicate = c.execute("""SELECT 1 FROM org_units
                WHERE company_id=? AND name=? AND
                ((parent_id IS NULL AND ? IS NULL) OR parent_id=?)""",
                (company["id"], name, parent_id, parent_id)).fetchone()
            if duplicate:
                raise ConflictError("organizational unit already exists under this parent")
            key = _id()
            c.execute("INSERT INTO org_units VALUES(?,?,?,?,?)",
                      (key, company["id"], parent_id, name, _now()))
            self._audit(c, "OWNER", "org_unit.created", "org_unit", key, "ALLOW")
            return key

    def get_organization_structure(self) -> dict[str, Any]:
        """Return a deterministic tree of units, positions and active occupants."""
        with self._read() as c:
            company = c.execute("SELECT * FROM opc_company LIMIT 1").fetchone()
            if not company:
                raise NotFoundError("Create the OPC company first")
            units = c.execute("""SELECT id,parent_id,name,created_at FROM org_units
                WHERE company_id=? ORDER BY name,id""", (company["id"],)).fetchall()
            positions = c.execute("""SELECT p.id,p.org_unit_id,p.code,p.title,p.mandate,p.active,
                g.id AS agent_id,g.agent_key,g.display_name AS agent_name,
                g.provider,g.model_ref,g.status AS agent_status
                FROM positions p
                LEFT JOIN agent_assignments a ON a.position_id=p.id AND a.ends_at IS NULL
                LEFT JOIN agents g ON g.id=a.agent_id
                WHERE p.company_id=? ORDER BY p.code,g.agent_key""",
                (company["id"],)).fetchall()
            nodes = {row["id"]: {
                "id": row["id"], "name": row["name"], "positions": [], "children": []
            } for row in units}
            roots = []
            for row in units:
                node = nodes[row["id"]]
                if row["parent_id"] is None:
                    roots.append(node)
                elif row["parent_id"] in nodes:
                    nodes[row["parent_id"]]["children"].append(node)
            unassigned_positions = []
            for row in positions:
                position = {
                    "id": row["id"], "code": row["code"], "title": row["title"],
                    "mandate": row["mandate"], "active": bool(row["active"]),
                    "occupants": [],
                }
                if row["agent_id"]:
                    position["occupants"].append({
                        "agent_id": row["agent_id"], "agent_key": row["agent_key"],
                        "display_name": row["agent_name"], "provider": row["provider"],
                        "model_ref": row["model_ref"], "status": row["agent_status"],
                    })
                if row["org_unit_id"] and row["org_unit_id"] in nodes:
                    nodes[row["org_unit_id"]]["positions"].append(position)
                else:
                    unassigned_positions.append(position)
            return {
                "company": {
                    "id": company["id"], "legal_name": company["legal_name"],
                    "country_code": company["country_code"], "currency": company["currency"],
                },
                "units": roots,
                "unassigned_positions": unassigned_positions,
            }

    def create_position(self, code: str, title: str, *, mandate: str = "",
                        org_unit_id: str | None = None) -> str:
        code, title = _required(code, "code"), _required(title, "title")
        with self._tx() as c:
            company = c.execute("SELECT id FROM opc_company").fetchone()
            if not company:
                raise NotFoundError("Create the OPC company first")
            if org_unit_id and not c.execute(
                "SELECT 1 FROM org_units WHERE id=? AND company_id=?",
                (org_unit_id, company["id"]),
            ).fetchone():
                raise NotFoundError("org unit not found")
            key = _id()
            try:
                c.execute("INSERT INTO positions VALUES(?,?,?,?,?,?,?,?)",
                          (key, company["id"], org_unit_id, code, title, mandate, 1, _now()))
            except sqlite3.IntegrityError as exc:
                raise ConflictError(f"Position code already exists: {code}") from exc
            self._audit(c, "OWNER", "position.created", "position", key, "ALLOW")
            return key

    def register_agent(self, agent_key: str, display_name: str, *,
                       provider: str | None = None, model_ref: str | None = None) -> str:
        agent_key = _required(agent_key, "agent_key")
        display_name = _required(display_name, "display_name")
        with self._tx() as c:
            company = c.execute("SELECT id FROM opc_company").fetchone()
            if not company:
                raise NotFoundError("Create the OPC company first")
            key = _id()
            try:
                c.execute("INSERT INTO agents VALUES(?,?,?,?,?,?,?,?)",
                          (key, company["id"], agent_key, display_name,
                           provider, model_ref, "ACTIVE", _now()))
            except sqlite3.IntegrityError as exc:
                raise ConflictError(f"Agent key already exists: {agent_key}") from exc
            self._audit(c, "OWNER", "agent.registered", "agent", key, "ALLOW")
            return key

    def assign_agent(self, agent_id: str, position_id: str) -> str:
        with self._tx() as c:
            agent = c.execute("SELECT company_id,status FROM agents WHERE id=?",
                              (agent_id,)).fetchone()
            position = c.execute("SELECT company_id,active FROM positions WHERE id=?",
                                 (position_id,)).fetchone()
            if not agent or not position:
                raise NotFoundError("agent or position not found")
            if agent["company_id"] != position["company_id"]:
                raise ValidationError("cross-company assignment is forbidden")
            if agent["status"] != "ACTIVE" or not position["active"]:
                raise ValidationError("inactive agent or position cannot be assigned")
            assignment_id = _id()
            c.execute("INSERT INTO agent_assignments VALUES(?,?,?,?,?)",
                      (assignment_id, agent_id, position_id, _now(), None))
            self._audit(c, "OWNER", "agent.assigned", "assignment", assignment_id, "ALLOW")
            return assignment_id

    def end_agent_assignment(self, assignment_id: str, *, ended_by: str = "OWNER",
                             reason: str = "") -> None:
        """Close an assignment; its position-bound grants cease to authorize."""
        ended_by = _required(ended_by, "ended_by")
        with self._tx() as c:
            row = c.execute("""SELECT agent_id,position_id,ends_at
                FROM agent_assignments WHERE id=?""", (assignment_id,)).fetchone()
            if not row:
                raise NotFoundError("agent assignment not found")
            if row["ends_at"] is not None:
                raise ConflictError("agent assignment is already closed")
            ended_at = _now()
            c.execute("UPDATE agent_assignments SET ends_at=? WHERE id=? AND ends_at IS NULL",
                      (ended_at, assignment_id))
            c.execute("""UPDATE agent_contracts SET status='REVOKED',ends_at=?
                WHERE agent_id=? AND position_id=? AND status='ACTIVE'""",
                (ended_at, row["agent_id"], row["position_id"]))
            self._audit(c, ended_by, "agent.assignment_ended", "assignment",
                        assignment_id, "ALLOW", {"agent_id": row["agent_id"],
                        "position_id": row["position_id"], "reason": reason})

    def grant_permission(self, agent_id: str, position_id: str, permission: str, *,
                         resource_scope: str = "*", granted_by: str = "OWNER",
                         valid_until: str | None = None) -> str:
        permission = _required(permission, "permission")
        resource_scope = _required(resource_scope, "resource_scope")
        with self._tx() as c:
            active = c.execute("""SELECT 1 FROM agent_assignments
                WHERE agent_id=? AND position_id=? AND ends_at IS NULL""",
                (agent_id, position_id)).fetchone()
            if not active:
                raise ValidationError("permission requires an active agent-position assignment")
            key = _id()
            c.execute("INSERT INTO permission_grants VALUES(?,?,?,?,?,?,?,?,?)",
                      (key, agent_id, position_id, permission, resource_scope,
                       valid_until, _required(granted_by, "granted_by"), _now(), None))
            self._audit(c, granted_by, "permission.granted", "grant", key, "ALLOW",
                        {"permission": permission, "scope": resource_scope})
            return key

    def add_approval_policy(self, permission: str, *, resource_scope: str = "*",
                            required_approver: str = "OWNER") -> str:
        permission = _required(permission, "permission")
        with self._tx() as c:
            company = c.execute("SELECT id FROM opc_company").fetchone()
            if not company:
                raise NotFoundError("Create the OPC company first")
            key = _id()
            c.execute("INSERT INTO approval_policies VALUES(?,?,?,?,1)",
                      (key, company["id"], permission, resource_scope,
                       _required(required_approver, "required_approver")))
            self._audit(c, "OWNER", "approval_policy.created", "policy", key, "ALLOW")
            return key

    def authorize(self, agent_id: str, permission: str, resource: str, *,
                  operation_id: str | None = None,
                  payload_digest: str | None = None) -> dict[str, Any]:
        permission, resource = _required(permission, "permission"), _required(resource, "resource")
        if (operation_id is None) != (payload_digest is None):
            raise ValidationError("operation_id and payload_digest must be supplied together")
        if operation_id is not None:
            operation_id = _required(operation_id, "operation_id")
            payload_digest = _required(payload_digest, "payload_digest")
        with self._tx() as c:
            policy = None
            approved = None
            agent = c.execute("SELECT status FROM agents WHERE id=?", (agent_id,)).fetchone()
            if not agent or agent["status"] != "ACTIVE":
                decision, reason, position_id = "DENY", "agent_missing_or_inactive", None
            else:
                assignments = c.execute("""SELECT p.id FROM agent_assignments a
                    JOIN positions p ON p.id=a.position_id
                    WHERE a.agent_id=? AND a.ends_at IS NULL AND p.active=1""",
                    (agent_id,)).fetchall()
                position_id = None
                granted = False
                for row in assignments:
                    position_id = row["id"]
                    grants = c.execute("""SELECT 1 FROM permission_grants
                        WHERE agent_id=? AND position_id=? AND permission=?
                        AND revoked_at IS NULL
                        AND (resource_scope='*' OR resource_scope=?)
                        AND (valid_until IS NULL OR valid_until>?)""",
                        (agent_id, position_id, permission, resource, _now())).fetchone()
                    if grants:
                        granted = True
                        break
                if not granted:
                    decision, reason = "DENY", "no_matching_active_grant"
                else:
                    policy = c.execute("""SELECT 1 FROM approval_policies ap
                        JOIN agents ag ON ag.company_id=ap.company_id
                        WHERE ag.id=? AND ap.permission=? AND ap.active=1
                        AND (ap.resource_scope='*' OR ap.resource_scope=?)""",
                        (agent_id, permission, resource)).fetchone()
                    if policy:
                        approved = None
                        if operation_id is not None:
                            approved = c.execute("""SELECT id FROM approvals
                                WHERE agent_id=? AND permission=? AND resource=?
                                AND operation_id=? AND payload_digest=?
                                AND status='APPROVED' AND consumed_at IS NULL
                                AND (expires_at IS NULL OR expires_at>?)
                                ORDER BY decided_at DESC LIMIT 1""",
                                (agent_id, permission, resource, operation_id,
                                 payload_digest, _now())).fetchone()
                        if approved:
                            decision, reason = "ALLOW", "operation_bound_owner_approval"
                        else:
                            decision, reason = "REQUIRES_APPROVAL", "approval_policy_matches"
                    else:
                        decision, reason = "ALLOW", "active_grant_matches"
            self._audit(c, agent_id, "authorization.checked", "resource", resource,
                        decision, {"permission": permission, "reason": reason})
            return {"decision": decision, "reason": reason, "agent_id": agent_id,
                    "permission": permission, "resource": resource,
                    "operation_id": operation_id, "payload_digest": payload_digest,
                    "approval_id": approved["id"] if decision == "ALLOW" and policy else None}

    def request_approval(self, agent_id: str, permission: str, resource: str, *,
                         operation_id: str, payload_digest: str,
                         expires_at: str | None = None) -> str:
        operation_id = _required(operation_id, "operation_id")
        payload_digest = _required(payload_digest, "payload_digest")
        if expires_at is not None:
            try:
                expiry = datetime.fromisoformat(expires_at)
            except ValueError as exc:
                raise ValidationError("expires_at must be an ISO-8601 datetime") from exc
            if expiry.tzinfo is None or expiry <= datetime.now(timezone.utc):
                raise ValidationError("expires_at must be a future timezone-aware datetime")
        result = self.authorize(agent_id, permission, resource,
                                operation_id=operation_id, payload_digest=payload_digest)
        if result["decision"] != "REQUIRES_APPROVAL":
            raise ValidationError("approval request requires REQUIRES_APPROVAL decision")
        key = _id()
        with self._tx() as c:
            c.execute("""INSERT INTO approvals
                (id,agent_id,permission,resource,status,requested_at,decided_at,
                 decided_by,note,operation_id,payload_digest,policy_version,expires_at,consumed_at)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,NULL)""",
                (key, agent_id, permission, resource, "PENDING", _now(),
                 None, None, None, operation_id, payload_digest, 1, expires_at))
            self._audit(c, agent_id, "approval.requested", "approval", key, "ALLOW")
        return key

    def decide_approval(self, approval_id: str, *, approved: bool,
                        decided_by: str, note: str = "") -> None:
        decided_by = _required(decided_by, "decided_by")
        with self._tx() as c:
            row = c.execute("""SELECT a.status, o.id AS owner_id
                FROM approvals a JOIN agents g ON g.id=a.agent_id
                JOIN opc_owner o ON o.company_id=g.company_id
                WHERE a.id=?""", (approval_id,)).fetchone()
            if not row:
                raise NotFoundError("approval not found")
            if decided_by != row["owner_id"]:
                raise ValidationError("only the registered human owner may decide this approval")
            if row["status"] != "PENDING":
                raise ConflictError("approval is already decided")
            status = "APPROVED" if approved else "REJECTED"
            c.execute("""UPDATE approvals SET status=?,decided_at=?,decided_by=?,note=?
                         WHERE id=? AND status='PENDING'""",
                      (status, _now(), decided_by, note, approval_id))
            self._audit(c, decided_by, "approval.decided", "approval", approval_id,
                        status, {"note": note})

    def consume_approval(self, approval_id: str, *, operation_id: str,
                         payload_digest: str) -> None:
        """Atomically consume a one-time approval immediately before dispatch.

        The dispatching service must call this successfully before executing the
        operation. It must independently authenticate the owner at decision time.
        """
        operation_id = _required(operation_id, "operation_id")
        payload_digest = _required(payload_digest, "payload_digest")
        with self._tx() as c:
            row = c.execute("""SELECT status,operation_id,payload_digest,expires_at,consumed_at
                FROM approvals WHERE id=?""", (approval_id,)).fetchone()
            if not row:
                raise NotFoundError("approval not found")
            if row["status"] != "APPROVED":
                raise ValidationError("only approved requests can be consumed")
            if row["consumed_at"] is not None:
                raise ConflictError("approval has already been consumed")
            if row["operation_id"] != operation_id or row["payload_digest"] != payload_digest:
                raise ValidationError("approval does not match this operation and payload")
            if row["expires_at"] and row["expires_at"] <= _now():
                raise ValidationError("approval has expired")
            # Revalidate authority at consumption time: an approval cannot
            # outlive a revoked grant, ended assignment, or suspended agent.
            authority = c.execute("""SELECT 1
                FROM approvals a
                JOIN agents g ON g.id=a.agent_id AND g.status='ACTIVE'
                JOIN agent_assignments x ON x.agent_id=g.id AND x.ends_at IS NULL
                JOIN positions p ON p.id=x.position_id AND p.active=1
                JOIN permission_grants pg ON pg.agent_id=g.id
                  AND pg.position_id=p.id AND pg.permission=a.permission
                  AND pg.revoked_at IS NULL
                  AND (pg.resource_scope='*' OR pg.resource_scope=a.resource)
                  AND (pg.valid_until IS NULL OR pg.valid_until>?)
                WHERE a.id=? LIMIT 1""", (_now(), approval_id)).fetchone()
            if not authority:
                raise ValidationError("agent authority is no longer active; approval cannot be consumed")
            consumed_at = _now()
            c.execute("UPDATE approvals SET consumed_at=? WHERE id=? AND consumed_at IS NULL",
                      (consumed_at, approval_id))
            self._audit(c, "SYSTEM", "approval.consumed", "approval", approval_id,
                        "ALLOW", {"operation_id": operation_id,
                                  "payload_digest": payload_digest})

    def create_agent_contract(
        self, agent_id: str, position_id: str, *, purpose: str,
        responsibilities: list[str], objectives: list[dict[str, Any]],
        constraints: list[str], metrics: list[dict[str, Any]],
        created_by: str = "OWNER",
    ) -> str:
        """Create a versioned mandate for an agent in an active position."""
        purpose = _required(purpose, "purpose")
        created_by = _required(created_by, "created_by")
        for field, value in (("responsibilities", responsibilities),
                             ("objectives", objectives),
                             ("constraints", constraints), ("metrics", metrics)):
            if not isinstance(value, list):
                raise ValidationError(f"{field} must be a list")
        if not responsibilities:
            raise ValidationError("at least one responsibility is required")
        if any(not isinstance(item, str) or not item.strip() for item in responsibilities):
            raise ValidationError("responsibilities must contain non-empty strings")
        for field, values in (("objectives", objectives), ("metrics", metrics)):
            if any(not isinstance(item, dict) for item in values):
                raise ValidationError(f"{field} entries must be objects")
        if any(not isinstance(item, str) or not item.strip() for item in constraints):
            raise ValidationError("constraints must contain non-empty strings")
        with self._tx() as c:
            assignment = c.execute("""SELECT 1 FROM agent_assignments a
                JOIN agents g ON g.id=a.agent_id AND g.status='ACTIVE'
                JOIN positions p ON p.id=a.position_id AND p.active=1
                WHERE a.agent_id=? AND a.position_id=? AND a.ends_at IS NULL""",
                (agent_id, position_id)).fetchone()
            if not assignment:
                raise ValidationError("contract requires an active agent-position assignment")
            version_row = c.execute("""SELECT COALESCE(MAX(version),0) AS version
                FROM agent_contracts WHERE agent_id=? AND position_id=?""",
                (agent_id, position_id)).fetchone()
            version = int(version_row["version"]) + 1
            c.execute("""UPDATE agent_contracts SET status='SUPERSEDED',ends_at=?
                WHERE agent_id=? AND position_id=? AND status='ACTIVE'""",
                (_now(), agent_id, position_id))
            contract_id = _id()
            c.execute("""INSERT INTO agent_contracts
                (id,agent_id,position_id,version,purpose,responsibilities_json,
                 objectives_json,constraints_json,metrics_json,starts_at,ends_at,
                 status,created_by,created_at)
                VALUES(?,?,?,?,?,?,?,?,?,?,NULL,'ACTIVE',?,?)""",
                (contract_id, agent_id, position_id, version, purpose,
                 json.dumps(responsibilities, ensure_ascii=False, sort_keys=True),
                 json.dumps(objectives, ensure_ascii=False, sort_keys=True),
                 json.dumps(constraints, ensure_ascii=False, sort_keys=True),
                 json.dumps(metrics, ensure_ascii=False, sort_keys=True),
                 _now(), created_by, _now()))
            self._audit(c, created_by, "agent_contract.created", "agent_contract",
                        contract_id, "ALLOW", {"agent_id": agent_id,
                        "position_id": position_id, "version": version})
            return contract_id

    def get_active_agent_contract(self, agent_id: str, position_id: str) -> dict[str, Any]:
        with self._read() as c:
            row = c.execute("""SELECT * FROM agent_contracts
                WHERE agent_id=? AND position_id=? AND status='ACTIVE'
                ORDER BY version DESC LIMIT 1""", (agent_id, position_id)).fetchone()
            if not row:
                raise NotFoundError("active agent contract not found")
            result = dict(row)
            for field in ("responsibilities", "objectives", "constraints", "metrics"):
                result[field] = json.loads(result.pop(f"{field}_json"))
            return result

    def record_metric_observation(
        self, agent_id: str, contract_id: str, metric_id: str, period: str,
        value: Any, *, evidence_ref: str | None = None,
        submitted_by: str | None = None,
    ) -> str:
        """Record a claim against a metric in the agent's active mandate.

        A submitted observation is PENDING and never counts as verified output.
        Evidence is attached at submission or supplied by an independent verifier.
        """
        metric_id = _required(metric_id, "metric_id")
        period = _required(period, "period")
        try:
            value_json = json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)
        except (TypeError, ValueError) as exc:
            raise ValidationError("metric value must be valid JSON data") from exc
        if evidence_ref is not None:
            evidence_ref = _required(evidence_ref, "evidence_ref")
        with self._tx() as c:
            row = c.execute("""SELECT ac.agent_id,ac.metrics_json,ac.status,
                g.status AS agent_status,a.ends_at,p.active AS position_active
                FROM agent_contracts ac
                JOIN agents g ON g.id=ac.agent_id
                JOIN positions p ON p.id=ac.position_id
                JOIN agent_assignments a ON a.agent_id=ac.agent_id
                  AND a.position_id=ac.position_id AND a.ends_at IS NULL
                WHERE ac.id=? AND ac.agent_id=? AND ac.status='ACTIVE'
                LIMIT 1""", (contract_id, agent_id)).fetchone()
            if not row or row["agent_status"] != "ACTIVE" or not row["position_active"]:
                raise ValidationError("observation requires an active agent and active contract assignment")
            metrics = json.loads(row["metrics_json"])
            if not any(isinstance(item, dict) and item.get("id") == metric_id for item in metrics):
                raise ValidationError("metric_id is not declared in the active agent contract")
            observation_id = _id()
            try:
                c.execute("""INSERT INTO agent_metric_observations
                    (id,agent_id,contract_id,metric_id,period,value_json,evidence_ref,
                     status,submitted_at)
                    VALUES(?,?,?,?,?,?,?,'PENDING',?)""",
                    (observation_id, agent_id, contract_id, metric_id, period,
                     value_json, evidence_ref, _now()))
            except sqlite3.IntegrityError as exc:
                raise ConflictError("an observation already exists for this agent, metric and period") from exc
            self._audit(c, submitted_by or agent_id, "agent_metric.submitted",
                        "agent_metric_observation", observation_id, "PENDING",
                        {"contract_id": contract_id, "metric_id": metric_id, "period": period})
            return observation_id

    def verify_metric_observation(
        self, observation_id: str, *, verified_by: str,
        evidence_ref: str, note: str = "",
    ) -> None:
        """Independently verify a pending observation; caller identity must be authenticated upstream."""
        verified_by = _required(verified_by, "verified_by")
        evidence_ref = _required(evidence_ref, "evidence_ref")
        with self._tx() as c:
            row = c.execute("""SELECT status,agent_id FROM agent_metric_observations
                WHERE id=?""", (observation_id,)).fetchone()
            if not row:
                raise NotFoundError("metric observation not found")
            if row["status"] != "PENDING":
                raise ConflictError("only pending observations can be verified")
            if row["agent_id"] == verified_by:
                raise ValidationError("an agent cannot verify its own performance observation")
            c.execute("""UPDATE agent_metric_observations
                SET status='VERIFIED',evidence_ref=?,verified_at=?,verified_by=?,
                    verification_note=? WHERE id=? AND status='PENDING'""",
                (evidence_ref, _now(), verified_by, note, observation_id))
            self._audit(c, verified_by, "agent_metric.verified",
                        "agent_metric_observation", observation_id, "VERIFIED",
                        {"agent_id": row["agent_id"], "evidence_ref": evidence_ref})

    def reject_metric_observation(
        self, observation_id: str, *, rejected_by: str, reason: str,
    ) -> None:
        rejected_by = _required(rejected_by, "rejected_by")
        reason = _required(reason, "reason")
        with self._tx() as c:
            row = c.execute("""SELECT status,agent_id FROM agent_metric_observations
                WHERE id=?""", (observation_id,)).fetchone()
            if not row:
                raise NotFoundError("metric observation not found")
            if row["status"] != "PENDING":
                raise ConflictError("only pending observations can be rejected")
            c.execute("""UPDATE agent_metric_observations
                SET status='REJECTED',verified_at=?,verified_by=?,verification_note=?
                WHERE id=? AND status='PENDING'""",
                (_now(), rejected_by, reason, observation_id))
            self._audit(c, rejected_by, "agent_metric.rejected",
                        "agent_metric_observation", observation_id, "REJECTED",
                        {"agent_id": row["agent_id"], "reason": reason})

    def get_agent_performance_summary(
        self, agent_id: str, contract_id: str, *, period: str | None = None,
    ) -> dict[str, Any]:
        """Summarize declared metrics; only VERIFIED observations count as results."""
        with self._read() as c:
            contract = c.execute("""SELECT metrics_json FROM agent_contracts
                WHERE id=? AND agent_id=?""", (contract_id, agent_id)).fetchone()
            if not contract:
                raise NotFoundError("agent contract not found")
            metrics = json.loads(contract["metrics_json"])
            query = """SELECT metric_id,status,value_json,evidence_ref,period,
                submitted_at,verified_at,verified_by,verification_note
                FROM agent_metric_observations
                WHERE agent_id=? AND contract_id=?"""
            params: list[Any] = [agent_id, contract_id]
            if period is not None:
                query += " AND period=?"
                params.append(_required(period, "period"))
            query += " ORDER BY period,metric_id"
            rows = c.execute(query, params).fetchall()
            summaries = []
            for metric in metrics:
                if not isinstance(metric, dict) or not metric.get("id"):
                    continue
                matching = [dict(row) for row in rows if row["metric_id"] == metric["id"]]
                verified = [item for item in matching if item["status"] == "VERIFIED"]
                summaries.append({
                    "metric": metric,
                    "verified_count": len(verified),
                    "pending_count": sum(item["status"] == "PENDING" for item in matching),
                    "rejected_count": sum(item["status"] == "REJECTED" for item in matching),
                    "verified_observations": [
                        {**item, "value": json.loads(item.pop("value_json"))}
                        for item in verified
                    ],
                })
            return {
                "agent_id": agent_id, "contract_id": contract_id,
                "period": period, "metrics": summaries,
                "verified_observation_count": sum(x["verified_count"] for x in summaries),
            }

    def create_performance_review(
        self, agent_id: str, contract_id: str, period: str, *,
        reviewer_id: str, findings: str,
        strengths: list[str] | None = None,
        gaps: list[str] | None = None,
        recommendations: list[str] | None = None,
    ) -> str:
        """Create a human-authored review with a frozen verified-evidence snapshot.

        Reviewer authentication and review authority must be enforced by the API.
        No automatic score is generated because metric semantics vary by contract.
        """
        period = _required(period, "period")
        reviewer_id = _required(reviewer_id, "reviewer_id")
        findings = _required(findings, "findings")
        strengths = [] if strengths is None else strengths
        gaps = [] if gaps is None else gaps
        recommendations = [] if recommendations is None else recommendations
        for field, values in (
            ("strengths", strengths), ("gaps", gaps),
            ("recommendations", recommendations),
        ):
            if not isinstance(values, list) or any(
                not isinstance(item, str) or not item.strip() for item in values
            ):
                raise ValidationError(f"{field} must contain non-empty strings")
        with self._tx() as c:
            contract = c.execute("""SELECT agent_id,metrics_json FROM agent_contracts
                WHERE id=? AND agent_id=?""", (contract_id, agent_id)).fetchone()
            if not contract:
                raise NotFoundError("agent contract not found")
            if reviewer_id == agent_id:
                raise ValidationError("an agent cannot review its own performance")
            agent = c.execute("SELECT status FROM agents WHERE id=?", (agent_id,)).fetchone()
            if not agent:
                raise NotFoundError("agent not found")
            metrics = json.loads(contract["metrics_json"])
            observation_rows = c.execute("""SELECT metric_id,value_json,evidence_ref,
                period,verified_at,verified_by FROM agent_metric_observations
                WHERE agent_id=? AND contract_id=? AND period=? AND status='VERIFIED'
                ORDER BY metric_id""", (agent_id, contract_id, period)).fetchall()
            verified = [dict(row) for row in observation_rows]
            for item in verified:
                item["value"] = json.loads(item.pop("value_json"))
            metric_index = {
                item["id"]: item for item in metrics
                if isinstance(item, dict) and item.get("id")
            }
            snapshot = {
                "period": period,
                "metrics": [
                    {"definition": metric_index[item["metric_id"]], **item}
                    for item in verified if item["metric_id"] in metric_index
                ],
                "verified_observation_count": len(verified),
            }
            review_id = _id()
            try:
                c.execute("""INSERT INTO agent_performance_reviews
                    (id,agent_id,contract_id,period,reviewer_id,findings,
                     strengths_json,gaps_json,recommendations_json,
                     evidence_snapshot_json,created_at)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                    (review_id, agent_id, contract_id, period, reviewer_id,
                     findings,
                     json.dumps(strengths, ensure_ascii=False),
                     json.dumps(gaps, ensure_ascii=False),
                     json.dumps(recommendations, ensure_ascii=False),
                     json.dumps(snapshot, ensure_ascii=False, sort_keys=True), _now()))
            except sqlite3.IntegrityError as exc:
                raise ConflictError("a performance review already exists for this agent, contract and period") from exc
            self._audit(c, reviewer_id, "agent_performance.review_created",
                        "agent_performance_review", review_id, "ALLOW",
                        {"agent_id": agent_id, "contract_id": contract_id,
                         "period": period, "verified_observation_count": len(verified)})
            return review_id

    def get_performance_reviews(
        self, agent_id: str, *, contract_id: str | None = None,
    ) -> list[dict[str, Any]]:
        with self._read() as c:
            query = "SELECT * FROM agent_performance_reviews WHERE agent_id=?"
            params: list[Any] = [agent_id]
            if contract_id is not None:
                query += " AND contract_id=?"
                params.append(contract_id)
            query += " ORDER BY period DESC,created_at DESC"
            rows = c.execute(query, params).fetchall()
            result = []
            for row in rows:
                item = dict(row)
                for field in (
                    "strengths_json", "gaps_json", "recommendations_json",
                    "evidence_snapshot_json",
                ):
                    item[field.removesuffix("_json")] = json.loads(item.pop(field))
                result.append(item)
            return result


    def create_objective(
        self, level: str, scope_type: str, scope_id: str | None, title: str, *,
        target_period: str, responsible_id: str, created_by: str = "OWNER",
        parent_id: str | None = None, description: str = "",
    ) -> str:
        """Create a hierarchical governance objective; it grants no permissions."""
        level = _required(level, "level").upper()
        scope_type = _required(scope_type, "scope_type").upper()
        title = _required(title, "title")
        target_period = _required(target_period, "target_period")
        responsible_id = _required(responsible_id, "responsible_id")
        created_by = _required(created_by, "created_by")
        description = description if isinstance(description, str) else (_ for _ in ()).throw(
            ValidationError("description must be a string"))
        ranks = {"STRATEGIC": 1, "TACTICAL": 2, "OPERATIONAL": 3}
        if level not in ranks:
            raise ValidationError("invalid objective level")
        if scope_type not in {"COMPANY", "ORG_UNIT", "POSITION", "AGENT"}:
            raise ValidationError("invalid objective scope")
        if scope_type == "COMPANY":
            if scope_id is not None:
                raise ValidationError("COMPANY scope_id must be None")
        else:
            scope_id = _required(scope_id or "", "scope_id")
        with self._tx() as c:
            company = c.execute("SELECT id FROM opc_company LIMIT 1").fetchone()
            if not company:
                raise NotFoundError("Create the OPC company first")
            if scope_type == "ORG_UNIT":
                exists = c.execute("SELECT 1 FROM org_units WHERE id=? AND company_id=?", (scope_id, company["id"])).fetchone()
            elif scope_type == "POSITION":
                exists = c.execute("SELECT 1 FROM positions WHERE id=? AND company_id=?", (scope_id, company["id"])).fetchone()
            elif scope_type == "AGENT":
                exists = c.execute("SELECT 1 FROM agents WHERE id=? AND company_id=?", (scope_id, company["id"])).fetchone()
            else:
                exists = True
            if not exists:
                raise NotFoundError("objective scope entity not found in this company")
            if parent_id:
                parent = c.execute("SELECT * FROM corporate_objectives WHERE id=? AND company_id=?", (parent_id, company["id"])).fetchone()
                if not parent:
                    raise NotFoundError("parent objective not found")
                if ranks[parent["level"]] >= ranks[level]:
                    raise ValidationError("parent objective must be at a higher hierarchy level")
                ptype, pid = parent["scope_type"], parent["scope_id"]
                compatible = ptype == "COMPANY" or (ptype == scope_type and pid == scope_id)
                if not compatible and ptype == "ORG_UNIT" and scope_type == "POSITION":
                    compatible = bool(c.execute(
                        "SELECT 1 FROM positions WHERE id=? AND org_unit_id=?",
                        (scope_id, pid),
                    ).fetchone())
                if not compatible and ptype == "POSITION" and scope_type == "AGENT":
                    compatible = bool(c.execute(
                        """SELECT 1 FROM agent_assignments WHERE agent_id=?
                           AND position_id=? AND ends_at IS NULL""",
                        (scope_id, pid),
                    ).fetchone())
                if not compatible and ptype == "ORG_UNIT" and scope_type == "AGENT":
                    compatible = bool(c.execute(
                        """SELECT 1 FROM agent_assignments a
                           JOIN positions p ON p.id=a.position_id
                           WHERE a.agent_id=? AND a.ends_at IS NULL
                           AND p.org_unit_id=?""",
                        (scope_id, pid),
                    ).fetchone())
                if not compatible:
                    raise ValidationError("child objective scope must be contained by its parent scope")
            key = _id()
            now = _now()
            c.execute("""INSERT INTO corporate_objectives
                (id,company_id,parent_id,level,scope_type,scope_id,title,description,
                 target_period,status,responsible_id,created_by,created_at,updated_at)
                VALUES(?,?,?,?,?,?,?,?,?,'DRAFT',?,?,?,?)""",
                (key, company["id"], parent_id, level, scope_type, scope_id, title,
                 description, target_period, responsible_id, created_by, now, now))
            self._audit(c, created_by, "objective.created", "objective", key, "ALLOW",
                        {"level": level, "scope_type": scope_type, "scope_id": scope_id,
                         "parent_id": parent_id})
            return key

    def set_objective_status(self, objective_id: str, status: str, *, changed_by: str) -> None:
        status = _required(status, "status").upper()
        changed_by = _required(changed_by, "changed_by")
        allowed = {
            "DRAFT": {"ACTIVE", "CANCELLED"},
            "ACTIVE": {"ON_HOLD", "ACHIEVED", "CANCELLED"},
            "ON_HOLD": {"ACTIVE", "CANCELLED"},
            "ACHIEVED": set(), "CANCELLED": set(),
        }
        if status not in allowed:
            raise ValidationError("invalid objective status")
        with self._tx() as c:
            row = c.execute("SELECT status FROM corporate_objectives WHERE id=?", (objective_id,)).fetchone()
            if not row:
                raise NotFoundError("objective not found")
            if status not in allowed[row["status"]]:
                raise ConflictError(f"invalid objective transition: {row['status']} -> {status}")
            c.execute("UPDATE corporate_objectives SET status=?,updated_at=? WHERE id=?",
                      (status, _now(), objective_id))
            self._audit(c, changed_by, "objective.status_changed", "objective", objective_id,
                        "ALLOW", {"from": row["status"], "to": status})

    def link_objective_metric(
        self, objective_id: str, agent_id: str, contract_id: str, metric_id: str, *,
        created_by: str,
    ) -> str:
        """Map one declared metric to an objective without converting units or granting authority."""
        metric_id = _required(metric_id, "metric_id")
        created_by = _required(created_by, "created_by")
        with self._tx() as c:
            objective = c.execute("SELECT status,scope_type,scope_id FROM corporate_objectives WHERE id=?",
                                  (objective_id,)).fetchone()
            contract = c.execute("SELECT agent_id,metrics_json FROM agent_contracts WHERE id=?",
                                 (contract_id,)).fetchone()
            if not objective or not contract:
                raise NotFoundError("objective or agent contract not found")
            if objective["status"] not in {"DRAFT", "ACTIVE"}:
                raise ConflictError("metrics can only be linked to draft or active objectives")
            if contract["agent_id"] != agent_id:
                raise ValidationError("contract does not belong to the specified agent")
            if objective["scope_type"] == "AGENT" and objective["scope_id"] != agent_id:
                raise ValidationError("agent is outside objective scope")
            metrics = json.loads(contract["metrics_json"])
            if not any(isinstance(m, dict) and m.get("id") == metric_id for m in metrics):
                raise ValidationError("metric is not declared in the agent contract")
            key = _id()
            try:
                c.execute("""INSERT INTO objective_metric_links
                    (id,objective_id,agent_id,contract_id,metric_id,created_by,created_at)
                    VALUES(?,?,?,?,?,?,?)""",
                    (key, objective_id, agent_id, contract_id, metric_id, created_by, _now()))
            except sqlite3.IntegrityError as exc:
                raise ConflictError("metric is already linked to this objective") from exc
            self._audit(c, created_by, "objective.metric_linked", "objective", objective_id,
                        "ALLOW", {"agent_id": agent_id, "contract_id": contract_id, "metric_id": metric_id})
            return key

    def get_objective_progress(self, objective_id: str, *, period: str | None = None) -> dict[str, Any]:
        """Return evidence ledger, not a fabricated percentage or cross-metric score."""
        with self._read() as c:
            objective = c.execute("SELECT * FROM corporate_objectives WHERE id=?", (objective_id,)).fetchone()
            if not objective:
                raise NotFoundError("objective not found")
            query = """SELECT l.agent_id,l.contract_id,l.metric_id,o.period,o.value_json,
                o.evidence_ref,o.verified_at,o.verified_by
                FROM objective_metric_links l
                JOIN agent_metric_observations o ON o.agent_id=l.agent_id
                  AND o.contract_id=l.contract_id AND o.metric_id=l.metric_id
                  AND o.status='VERIFIED'
                WHERE l.objective_id=?"""
            params: list[Any] = [objective_id]
            if period is not None:
                query += " AND o.period=?"
                params.append(_required(period, "period"))
            query += " ORDER BY o.period,l.agent_id,l.metric_id"
            rows = c.execute(query, params).fetchall()
            evidence = []
            for row in rows:
                item = dict(row)
                item["value"] = json.loads(item.pop("value_json"))
                evidence.append(item)
            return {"objective": dict(objective), "verified_evidence_count": len(evidence),
                    "verified_evidence": evidence,
                    "progress_semantics": "EVIDENCE_ONLY_NO_AGGREGATE_SCORE"}


    def create_risk(
        self, title: str, category: str, likelihood: int, impact: int, *,
        owner_ref: str, response_strategy: str, created_by: str,
        description: str = "", objective_id: str | None = None,
        due_date: str | None = None,
    ) -> str:
        """Register an organizational risk; risk scoring is likelihood x impact (1..25)."""
        title = _required(title, "title")
        category = _required(category, "category")
        owner_ref = _required(owner_ref, "owner_ref")
        created_by = _required(created_by, "created_by")
        response_strategy = _required(response_strategy, "response_strategy").upper()
        if response_strategy not in {"AVOID", "MITIGATE", "TRANSFER", "ACCEPT"}:
            raise ValidationError("invalid risk response strategy")
        for field, value in (("likelihood", likelihood), ("impact", impact)):
            if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 5:
                raise ValidationError(f"{field} must be an integer from 1 to 5")
        if not isinstance(description, str):
            raise ValidationError("description must be a string")
        with self._tx() as c:
            company = c.execute("SELECT id FROM opc_company LIMIT 1").fetchone()
            if not company:
                raise NotFoundError("Create the OPC company first")
            if objective_id and not c.execute(
                "SELECT 1 FROM corporate_objectives WHERE id=? AND company_id=?",
                (objective_id, company["id"]),
            ).fetchone():
                raise NotFoundError("risk objective not found in this company")
            key, now = _id(), _now()
            c.execute("""INSERT INTO opc_risks
                (id,company_id,objective_id,title,description,category,likelihood,impact,
                 response_strategy,owner_ref,due_date,status,created_by,created_at,updated_at)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,'OPEN',?,?,?)""",
                (key, company["id"], objective_id, title, description, category,
                 likelihood, impact, response_strategy, owner_ref, due_date,
                 created_by, now, now))
            self._audit(c, created_by, "risk.created", "risk", key, "ALLOW",
                        {"inherent_score": likelihood * impact, "category": category,
                         "objective_id": objective_id})
            return key

    def update_risk_assessment(
        self, risk_id: str, *, changed_by: str, status: str | None = None,
        likelihood: int | None = None, impact: int | None = None,
        response_strategy: str | None = None, owner_ref: str | None = None,
        due_date: str | None = None, residual_likelihood: int | None = None,
        residual_impact: int | None = None,
    ) -> None:
        changed_by = _required(changed_by, "changed_by")
        for field, value in (("likelihood", likelihood), ("impact", impact),
                             ("residual_likelihood", residual_likelihood),
                             ("residual_impact", residual_impact)):
            if value is not None and (
                isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 5
            ):
                raise ValidationError(f"{field} must be an integer from 1 to 5")
        if (residual_likelihood is None) != (residual_impact is None):
            raise ValidationError("residual_likelihood and residual_impact must be supplied together")
        if response_strategy is not None:
            response_strategy = _required(response_strategy, "response_strategy").upper()
            if response_strategy not in {"AVOID", "MITIGATE", "TRANSFER", "ACCEPT"}:
                raise ValidationError("invalid risk response strategy")
        if status is not None:
            status = _required(status, "status").upper()
            if status not in {"OPEN", "MITIGATING", "ACCEPTED", "CLOSED"}:
                raise ValidationError("invalid risk status")
        if owner_ref is not None:
            owner_ref = _required(owner_ref, "owner_ref")
        with self._tx() as c:
            row = c.execute("SELECT * FROM opc_risks WHERE id=?", (risk_id,)).fetchone()
            if not row:
                raise NotFoundError("risk not found")
            values = {
                "status": status or row["status"],
                "likelihood": likelihood if likelihood is not None else row["likelihood"],
                "impact": impact if impact is not None else row["impact"],
                "response_strategy": response_strategy or row["response_strategy"],
                "owner_ref": owner_ref or row["owner_ref"],
                "due_date": due_date if due_date is not None else row["due_date"],
                "residual_likelihood": residual_likelihood if residual_likelihood is not None else row["residual_likelihood"],
                "residual_impact": residual_impact if residual_impact is not None else row["residual_impact"],
            }
            if values["status"] == "CLOSED" and values["residual_likelihood"] is None:
                raise ValidationError("closing a risk requires a residual assessment")
            if (values["residual_likelihood"] is None) != (values["residual_impact"] is None):
                raise ValidationError("residual assessment must include likelihood and impact")
            c.execute("""UPDATE opc_risks SET status=?,likelihood=?,impact=?,
                response_strategy=?,owner_ref=?,due_date=?,residual_likelihood=?,
                residual_impact=?,updated_at=? WHERE id=?""",
                (*values.values(), _now(), risk_id))
            self._audit(c, changed_by, "risk.assessment_updated", "risk", risk_id,
                        "ALLOW", {"status": values["status"],
                         "inherent_score": values["likelihood"] * values["impact"],
                         "residual_score": (values["residual_likelihood"] * values["residual_impact"])
                           if values["residual_likelihood"] is not None else None})

    def list_risks(self, *, status: str | None = None,
                   objective_id: str | None = None) -> list[dict[str, Any]]:
        with self._read() as c:
            query = "SELECT * FROM opc_risks WHERE 1=1"
            params: list[Any] = []
            if status is not None:
                query += " AND status=?"
                params.append(_required(status, "status").upper())
            if objective_id is not None:
                query += " AND objective_id=?"
                params.append(objective_id)
            query += " ORDER BY (likelihood*impact) DESC,created_at"
            rows = c.execute(query, params).fetchall()
            result = []
            for row in rows:
                item = dict(row)
                item["inherent_score"] = item["likelihood"] * item["impact"]
                item["residual_score"] = (
                    item["residual_likelihood"] * item["residual_impact"]
                    if item["residual_likelihood"] is not None else None
                )
                result.append(item)
            return result

    def create_corrective_action(
        self, title: str, action_type: str, assignee_type: str, *,
        assignee_id: str | None, created_by: str,
        description: str = "", risk_id: str | None = None,
        objective_id: str | None = None, deviation_id: str | None = None,
        due_date: str | None = None,
    ) -> str:
        title = _required(title, "title")
        action_type = _required(action_type, "action_type").upper()
        assignee_type = _required(assignee_type, "assignee_type").upper()
        created_by = _required(created_by, "created_by")
        if action_type not in {"CORRECTIVE", "PREVENTIVE", "CONTINGENCY"}:
            raise ValidationError("invalid corrective action type")
        if assignee_type not in {"OWNER", "AGENT", "POSITION", "ORG_UNIT"}:
            raise ValidationError("invalid assignee type")
        if assignee_type == "OWNER":
            if assignee_id is not None:
                raise ValidationError("OWNER assignee_id must be None")
        else:
            assignee_id = _required(assignee_id or "", "assignee_id")
        if not isinstance(description, str):
            raise ValidationError("description must be a string")
        with self._tx() as c:
            company = c.execute("SELECT id FROM opc_company LIMIT 1").fetchone()
            if not company:
                raise NotFoundError("Create the OPC company first")
            if risk_id and not c.execute("SELECT 1 FROM opc_risks WHERE id=? AND company_id=?",
                                         (risk_id, company["id"])).fetchone():
                raise NotFoundError("risk not found in this company")
            if objective_id and not c.execute(
                "SELECT 1 FROM corporate_objectives WHERE id=? AND company_id=?",
                (objective_id, company["id"]),
            ).fetchone():
                raise NotFoundError("objective not found in this company")
            if deviation_id:
                deviation = c.execute(
                    "SELECT objective_id,company_id FROM opc_objective_deviations WHERE id=?",
                    (deviation_id,),
                ).fetchone()
                if not deviation or deviation["company_id"] != company["id"]:
                    raise NotFoundError("objective deviation not found in this company")
                if objective_id and objective_id != deviation["objective_id"]:
                    raise ValidationError("action objective must match deviation objective")
                objective_id = deviation["objective_id"]
            if not risk_id and not objective_id and not deviation_id:
                raise ValidationError("corrective action must reference a risk, objective or deviation")
            if assignee_type == "AGENT":
                exists = c.execute("SELECT 1 FROM agents WHERE id=? AND company_id=?",
                                    (assignee_id, company["id"])).fetchone()
            elif assignee_type == "POSITION":
                exists = c.execute("SELECT 1 FROM positions WHERE id=? AND company_id=?",
                                    (assignee_id, company["id"])).fetchone()
            elif assignee_type == "ORG_UNIT":
                exists = c.execute("SELECT 1 FROM org_units WHERE id=? AND company_id=?",
                                    (assignee_id, company["id"])).fetchone()
            else:
                exists = True
            if not exists:
                raise NotFoundError("corrective action assignee not found in this company")
            key, now = _id(), _now()
            c.execute("""INSERT INTO opc_corrective_actions
                (id,company_id,risk_id,objective_id,title,description,action_type,
                 assignee_type,assignee_id,due_date,status,created_by,created_at,updated_at,deviation_id)
                VALUES(?,?,?,?,?,?,?,?,?,?,'PROPOSED',?,?,?,?)""",
                (key, company["id"], risk_id, objective_id, title, description,
                 action_type, assignee_type, assignee_id, due_date, created_by, now, now, deviation_id))
            self._audit(c, created_by, "corrective_action.proposed",
                        "corrective_action", key, "ALLOW",
                        {"risk_id": risk_id, "objective_id": objective_id,
                         "deviation_id": deviation_id,
                         "assignee_type": assignee_type, "assignee_id": assignee_id})
            return key

    def transition_corrective_action(
        self, action_id: str, new_status: str, *, changed_by: str,
        completion_evidence_ref: str | None = None,
    ) -> None:
        new_status = _required(new_status, "new_status").upper()
        changed_by = _required(changed_by, "changed_by")
        transitions = {
            "PROPOSED": {"APPROVED", "CANCELLED"},
            "APPROVED": {"IN_PROGRESS", "CANCELLED"},
            "IN_PROGRESS": {"COMPLETED", "CANCELLED"},
            "COMPLETED": set(), "CANCELLED": set(),
        }
        if new_status not in transitions:
            raise ValidationError("invalid corrective action status")
        if new_status == "COMPLETED":
            completion_evidence_ref = _required(completion_evidence_ref or "", "completion_evidence_ref")
        elif completion_evidence_ref is not None:
            completion_evidence_ref = _required(completion_evidence_ref, "completion_evidence_ref")
        with self._tx() as c:
            row = c.execute("SELECT status FROM opc_corrective_actions WHERE id=?",
                             (action_id,)).fetchone()
            if not row:
                raise NotFoundError("corrective action not found")
            if new_status not in transitions[row["status"]]:
                raise ConflictError(f"invalid corrective action transition: {row['status']} -> {new_status}")
            approved_by = changed_by if new_status == "APPROVED" else None
            evidence = completion_evidence_ref if new_status == "COMPLETED" else None
            c.execute("""UPDATE opc_corrective_actions SET status=?,approved_by=COALESCE(?,approved_by),
                completion_evidence_ref=COALESCE(?,completion_evidence_ref),updated_at=? WHERE id=?""",
                (new_status, approved_by, evidence, _now(), action_id))
            self._audit(c, changed_by, "corrective_action.status_changed",
                        "corrective_action", action_id, "ALLOW",
                        {"from": row["status"], "to": new_status,
                         "completion_evidence_ref": evidence})

    def list_corrective_actions(
        self, *, status: str | None = None, risk_id: str | None = None,
        objective_id: str | None = None, deviation_id: str | None = None,
    ) -> list[dict[str, Any]]:
        with self._read() as c:
            query = "SELECT * FROM opc_corrective_actions WHERE 1=1"
            params: list[Any] = []
            if status is not None:
                query += " AND status=?"
                params.append(_required(status, "status").upper())
            if risk_id is not None:
                query += " AND risk_id=?"
                params.append(risk_id)
            if objective_id is not None:
                query += " AND objective_id=?"
                params.append(objective_id)
            if deviation_id is not None:
                query += " AND deviation_id=?"
                params.append(deviation_id)
            query += " ORDER BY CASE status WHEN 'PROPOSED' THEN 0 WHEN 'APPROVED' THEN 1 WHEN 'IN_PROGRESS' THEN 2 ELSE 3 END,due_date"
            return [dict(row) for row in c.execute(query, params).fetchall()]



    def record_objective_deviation(
        self, objective_id: str, period: str, deviation_type: str,
        severity: str, description: str, *, owner_ref: str,
        created_by: str, cause: str = "", risk_id: str | None = None,
        expected_value: Any | None = None, actual_value: Any | None = None,
        due_date: str | None = None, evidence_ref: str | None = None,
    ) -> str:
        """Record a traceable variance; values are stored, never generically scored."""
        objective_id = _required(objective_id, "objective_id")
        period = _required(period, "period")
        deviation_type = _required(deviation_type, "deviation_type")
        severity = _required(severity, "severity").upper()
        description = _required(description, "description")
        owner_ref = _required(owner_ref, "owner_ref")
        created_by = _required(created_by, "created_by")
        if severity not in {"LOW", "MODERATE", "HIGH", "CRITICAL"}:
            raise ValidationError("invalid deviation severity")
        if not isinstance(cause, str):
            raise ValidationError("cause must be a string")
        if (expected_value is None) != (actual_value is None):
            raise ValidationError("expected_value and actual_value must be supplied together")
        try:
            expected_json = json.dumps(expected_value, sort_keys=True) if expected_value is not None else None
            actual_json = json.dumps(actual_value, sort_keys=True) if actual_value is not None else None
        except (TypeError, ValueError) as exc:
            raise ValidationError("deviation values must be JSON serializable") from exc
        if evidence_ref is not None:
            evidence_ref = _required(evidence_ref, "evidence_ref")
        with self._tx() as c:
            objective = c.execute(
                "SELECT company_id FROM corporate_objectives WHERE id=?", (objective_id,)
            ).fetchone()
            if not objective:
                raise NotFoundError("objective not found")
            if risk_id:
                risk = c.execute(
                    "SELECT company_id,objective_id FROM opc_risks WHERE id=?", (risk_id,)
                ).fetchone()
                if not risk or risk["company_id"] != objective["company_id"]:
                    raise NotFoundError("risk not found in objective company")
                if risk["objective_id"] not in (None, objective_id):
                    raise ValidationError("linked risk belongs to a different objective")
            key, now = _id(), _now()
            c.execute("""INSERT INTO opc_objective_deviations
                (id,company_id,objective_id,risk_id,period,deviation_type,severity,
                 description,expected_value_json,actual_value_json,cause,owner_ref,
                 due_date,status,evidence_ref,created_by,created_at,updated_at)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,'OPEN',?,?,?,?)""",
                (key, objective["company_id"], objective_id, risk_id, period,
                 deviation_type, severity, description, expected_json, actual_json,
                 cause.strip(), owner_ref, due_date, evidence_ref, created_by, now, now))
            self._audit(c, created_by, "objective_deviation.recorded",
                        "objective_deviation", key, "ALLOW",
                        {"objective_id": objective_id, "risk_id": risk_id,
                         "severity": severity, "period": period})
            return key

    def transition_objective_deviation(
        self, deviation_id: str, new_status: str, *, changed_by: str,
        resolution_evidence_ref: str | None = None,
    ) -> None:
        new_status = _required(new_status, "new_status").upper()
        changed_by = _required(changed_by, "changed_by")
        transitions = {
            "OPEN": {"UNDER_REVIEW", "WAIVED"},
            "UNDER_REVIEW": {"ACTION_PROPOSED", "ADDRESSED", "WAIVED"},
            "ACTION_PROPOSED": {"UNDER_REVIEW", "ADDRESSED", "WAIVED"},
            "ADDRESSED": {"CLOSED", "UNDER_REVIEW"},
            "WAIVED": {"CLOSED", "UNDER_REVIEW"},
            "CLOSED": set(),
        }
        if new_status not in transitions:
            raise ValidationError("invalid objective deviation status")
        if new_status in {"ADDRESSED", "WAIVED", "CLOSED"}:
            resolution_evidence_ref = _required(
                resolution_evidence_ref or "", "resolution_evidence_ref"
            )
        elif resolution_evidence_ref is not None:
            resolution_evidence_ref = _required(
                resolution_evidence_ref, "resolution_evidence_ref"
            )
        with self._tx() as c:
            row = c.execute(
                "SELECT status FROM opc_objective_deviations WHERE id=?", (deviation_id,)
            ).fetchone()
            if not row:
                raise NotFoundError("objective deviation not found")
            if new_status not in transitions[row["status"]]:
                raise ConflictError(
                    f"invalid objective deviation transition: {row['status']} -> {new_status}"
                )
            c.execute("""UPDATE opc_objective_deviations
                SET status=?,resolution_evidence_ref=COALESCE(?,resolution_evidence_ref),
                    updated_at=? WHERE id=?""",
                (new_status, resolution_evidence_ref, _now(), deviation_id))
            self._audit(c, changed_by, "objective_deviation.status_changed",
                        "objective_deviation", deviation_id, "ALLOW",
                        {"from": row["status"], "to": new_status,
                         "resolution_evidence_ref": resolution_evidence_ref})

    def list_objective_deviations(
        self, *, objective_id: str | None = None, risk_id: str | None = None,
        status: str | None = None, severity: str | None = None,
        period: str | None = None,
    ) -> list[dict[str, Any]]:
        with self._read() as c:
            query = "SELECT * FROM opc_objective_deviations WHERE 1=1"
            params: list[Any] = []
            for column, value, field in (
                ("objective_id", objective_id, "objective_id"),
                ("risk_id", risk_id, "risk_id"),
                ("status", status.upper() if status else None, "status"),
                ("severity", severity.upper() if severity else None, "severity"),
                ("period", period, "period"),
            ):
                if value is not None:
                    query += f" AND {column}=?"
                    params.append(value)
            query += """ ORDER BY CASE severity WHEN 'CRITICAL' THEN 0
                WHEN 'HIGH' THEN 1 WHEN 'MODERATE' THEN 2 ELSE 3 END,created_at DESC"""
            rows = c.execute(query, params).fetchall()
            result = []
            for row in rows:
                item = dict(row)
                item["expected_value"] = json.loads(item.pop("expected_value_json")) if item["expected_value_json"] is not None else None
                item["actual_value"] = json.loads(item.pop("actual_value_json")) if item["actual_value_json"] is not None else None
                result.append(item)
            return result


    def create_executive_escalation(
        self, title: str, reason: str, decision_required: str, *,
        requested_by: str, priority: str = "HIGH", due_date: str | None = None,
        objective_id: str | None = None, risk_id: str | None = None,
        deviation_id: str | None = None, corrective_action_id: str | None = None,
    ) -> str:
        """Place a documented decision request in the owner's executive inbox."""
        title = _required(title, "title")
        reason = _required(reason, "reason")
        decision_required = _required(decision_required, "decision_required")
        requested_by = _required(requested_by, "requested_by")
        priority = _required(priority, "priority").upper()
        if priority not in {"NORMAL", "HIGH", "URGENT", "CRITICAL"}:
            raise ValidationError("invalid escalation priority")
        if not any((objective_id, risk_id, deviation_id, corrective_action_id)):
            raise ValidationError("escalation must reference at least one governed record")
        with self._tx() as c:
            company = c.execute("SELECT id FROM opc_company LIMIT 1").fetchone()
            if not company:
                raise NotFoundError("Create the OPC company first")
            checks = (
                (objective_id, "corporate_objectives"),
                (risk_id, "opc_risks"),
                (deviation_id, "opc_objective_deviations"),
                (corrective_action_id, "opc_corrective_actions"),
            )
            for value, table in checks:
                if value and not c.execute(
                    f"SELECT 1 FROM {table} WHERE id=? AND company_id=?",
                    (value, company["id"]),
                ).fetchone():
                    raise NotFoundError(f"{table} record not found in this company")
            key, now = _id(), _now()
            c.execute("""INSERT INTO opc_executive_escalations
                (id,company_id,objective_id,risk_id,deviation_id,corrective_action_id,
                 title,reason,decision_required,priority,requested_by,due_date,status,
                 created_at,updated_at)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,'OPEN',?,?)""",
                (key, company["id"], objective_id, risk_id, deviation_id,
                 corrective_action_id, title, reason, decision_required, priority,
                 requested_by, due_date, now, now))
            self._audit(c, requested_by, "executive_escalation.created",
                        "executive_escalation", key, "REQUIRES_APPROVAL",
                        {"priority": priority, "decision_required": decision_required,
                         "objective_id": objective_id, "risk_id": risk_id,
                         "deviation_id": deviation_id,
                         "corrective_action_id": corrective_action_id})
            return key

    def acknowledge_executive_escalation(
        self, escalation_id: str, *, acknowledged_by: str,
    ) -> None:
        acknowledged_by = _required(acknowledged_by, "acknowledged_by")
        with self._tx() as c:
            row = c.execute(
                "SELECT status FROM opc_executive_escalations WHERE id=?",
                (escalation_id,),
            ).fetchone()
            if not row:
                raise NotFoundError("executive escalation not found")
            if row["status"] != "OPEN":
                raise ConflictError("only an open escalation can be acknowledged")
            c.execute("""UPDATE opc_executive_escalations
                SET status='ACKNOWLEDGED',updated_at=? WHERE id=?""",
                (_now(), escalation_id))
            self._audit(c, acknowledged_by, "executive_escalation.acknowledged",
                        "executive_escalation", escalation_id, "ALLOW")

    def decide_executive_escalation(
        self, escalation_id: str, decision: str, *, decided_by: str,
        rationale: str, decision_evidence_ref: str | None = None,
    ) -> None:
        decision = _required(decision, "decision").upper()
        decided_by = _required(decided_by, "decided_by")
        rationale = _required(rationale, "rationale")
        if decision not in {"APPROVE", "REJECT", "DEFER", "ACCEPT_RISK", "OTHER"}:
            raise ValidationError("invalid executive decision")
        if decision_evidence_ref is not None:
            decision_evidence_ref = _required(decision_evidence_ref, "decision_evidence_ref")
        with self._tx() as c:
            row = c.execute("""SELECT e.status,o.id AS owner_id
                FROM opc_executive_escalations e
                JOIN opc_owner o ON o.company_id=e.company_id
                WHERE e.id=?""", (escalation_id,)).fetchone()
            if not row:
                raise NotFoundError("executive escalation not found")
            if decided_by != row["owner_id"]:
                raise ValidationError("only the registered owner may decide an escalation")
            if row["status"] not in {"OPEN", "ACKNOWLEDGED"}:
                raise ConflictError("escalation is not awaiting a decision")
            now = _now()
            c.execute("""UPDATE opc_executive_escalations SET status='DECIDED',
                decision=?,decision_rationale=?,decided_by=?,decision_evidence_ref=?,
                decided_at=?,updated_at=? WHERE id=?""",
                (decision, rationale, decided_by, decision_evidence_ref, now, now, escalation_id))
            self._audit(c, decided_by, "executive_escalation.decided",
                        "executive_escalation", escalation_id, "ALLOW",
                        {"decision": decision, "rationale": rationale,
                         "decision_evidence_ref": decision_evidence_ref})

    def dismiss_executive_escalation(
        self, escalation_id: str, *, dismissed_by: str, rationale: str,
    ) -> None:
        dismissed_by = _required(dismissed_by, "dismissed_by")
        rationale = _required(rationale, "rationale")
        with self._tx() as c:
            row = c.execute("""SELECT e.status,o.id AS owner_id
                FROM opc_executive_escalations e
                JOIN opc_owner o ON o.company_id=e.company_id
                WHERE e.id=?""", (escalation_id,)).fetchone()
            if not row:
                raise NotFoundError("executive escalation not found")
            if dismissed_by != row["owner_id"]:
                raise ValidationError("only the registered owner may dismiss an escalation")
            if row["status"] not in {"OPEN", "ACKNOWLEDGED"}:
                raise ConflictError("escalation is not open")
            now = _now()
            c.execute("""UPDATE opc_executive_escalations SET status='DISMISSED',
                decision='OTHER',decision_rationale=?,decided_by=?,decided_at=?,
                updated_at=? WHERE id=?""",
                (rationale, dismissed_by, now, now, escalation_id))
            self._audit(c, dismissed_by, "executive_escalation.dismissed",
                        "executive_escalation", escalation_id, "ALLOW",
                        {"rationale": rationale})

    def list_executive_escalations(
        self, *, status: str | None = None, priority: str | None = None,
    ) -> list[dict[str, Any]]:
        with self._read() as c:
            query = "SELECT * FROM opc_executive_escalations WHERE 1=1"
            params: list[Any] = []
            if status is not None:
                query += " AND status=?"
                params.append(_required(status, "status").upper())
            if priority is not None:
                query += " AND priority=?"
                params.append(_required(priority, "priority").upper())
            query += """ ORDER BY CASE priority WHEN 'CRITICAL' THEN 0
                WHEN 'URGENT' THEN 1 WHEN 'HIGH' THEN 2 ELSE 3 END,
                due_date IS NULL,due_date,created_at"""
            return [dict(row) for row in c.execute(query, params).fetchall()]


    def get_executive_supervision_summary(self) -> dict[str, Any]:
        """Return auditable counts for the executive cockpit; never synthesize a score."""
        with self._read() as c:
            company = c.execute("SELECT id FROM opc_company LIMIT 1").fetchone()
            if not company:
                raise NotFoundError("Create the OPC company first")
            company_id = company["id"]
            def grouped(sql: str) -> dict[str, int]:
                return {row["key"]: row["total"] for row in c.execute(sql, (company_id,)).fetchall()}
            return {
                "company_id": company_id,
                "objectives_by_status": grouped("""SELECT status AS key,COUNT(*) AS total
                    FROM corporate_objectives WHERE company_id=? GROUP BY status"""),
                "open_deviations_by_severity": grouped("""SELECT severity AS key,COUNT(*) AS total
                    FROM opc_objective_deviations WHERE company_id=?
                    AND status NOT IN ('CLOSED','WAIVED') GROUP BY severity"""),
                "risks_by_status": grouped("""SELECT status AS key,COUNT(*) AS total
                    FROM opc_risks WHERE company_id=? GROUP BY status"""),
                "corrective_actions_by_status": grouped("""SELECT status AS key,COUNT(*) AS total
                    FROM opc_corrective_actions WHERE company_id=? GROUP BY status"""),
                "escalations_by_status": grouped("""SELECT status AS key,COUNT(*) AS total
                    FROM opc_executive_escalations WHERE company_id=? GROUP BY status"""),
                "critical_open_deviations": [dict(row) for row in c.execute("""
                    SELECT id,objective_id,risk_id,period,severity,description,
                           owner_ref,due_date,status
                    FROM opc_objective_deviations
                    WHERE company_id=? AND severity='CRITICAL'
                    AND status NOT IN ('CLOSED','WAIVED')
                    ORDER BY due_date IS NULL,due_date,created_at
                """, (company_id,)).fetchall()],
                "pending_owner_decisions": [dict(row) for row in c.execute("""
                    SELECT id,title,reason,decision_required,priority,requested_by,due_date,status
                    FROM opc_executive_escalations
                    WHERE company_id=? AND status IN ('OPEN','ACKNOWLEDGED')
                    ORDER BY CASE priority WHEN 'CRITICAL' THEN 0 WHEN 'URGENT' THEN 1
                         WHEN 'HIGH' THEN 2 ELSE 3 END,due_date IS NULL,due_date
                """, (company_id,)).fetchall()],
            }

    def revoke_permission(self, grant_id: str, *, revoked_by: str = "OWNER") -> None:
        revoked_by = _required(revoked_by, "revoked_by")
        with self._tx() as c:
            row = c.execute("SELECT revoked_at FROM permission_grants WHERE id=?",
                            (grant_id,)).fetchone()
            if not row:
                raise NotFoundError("permission grant not found")
            if row["revoked_at"] is not None:
                raise ConflictError("permission grant is already revoked")
            c.execute("UPDATE permission_grants SET revoked_at=? WHERE id=?",
                      (_now(), grant_id))
            self._audit(c, revoked_by, "permission.revoked", "grant", grant_id, "ALLOW")

    def set_agent_status(self, agent_id: str, status: str, *,
                         changed_by: str = "OWNER") -> None:
        if status not in {"ACTIVE", "SUSPENDED", "RETIRED"}:
            raise ValidationError("invalid agent status")
        with self._tx() as c:
            row = c.execute("SELECT id FROM agents WHERE id=?", (agent_id,)).fetchone()
            if not row:
                raise NotFoundError("agent not found")
            c.execute("UPDATE agents SET status=? WHERE id=?", (status, agent_id))
            self._audit(c, _required(changed_by, "changed_by"), "agent.status_changed",
                        "agent", agent_id, "ALLOW", {"status": status})

    def list_audit_events(self, *, limit: int = 100) -> list[dict[str, Any]]:
        if not isinstance(limit, int) or not 1 <= limit <= 1000:
            raise ValidationError("limit must be between 1 and 1000")
        with self._read() as c:
            rows = c.execute("""SELECT * FROM audit_events
                ORDER BY occurred_at DESC LIMIT ?""", (limit,)).fetchall()
            return [dict(row) for row in rows]
