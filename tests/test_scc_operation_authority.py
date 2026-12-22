"""Tests for the SCC operation authority resolver.

Acceptance criterion:
"No execution may move to budget settlement merely because CAYU reported
that it finished. A verifiable chain must exist between authorization,
SCC operation, intent, execution and persisted result."
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from scc_core.execution_governance import ExecutionGovernanceStore
from scc_core.project_director import ProjectDirectorStore
from scc_core.planning import PlannedTask
from scc_core.governed_dispatch import GovernedDispatchCoordinator
from scc_core.models import OperationStatus
from scc_core.operation_authority import (
    AuthorityError,
    OperationAuthorityResolver,
)
from scc_core.store import SQLiteStore


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def _future(hours: int = 1) -> str:
    return (datetime.now(timezone.utc) + timedelta(hours=hours)).isoformat(
        timespec="microseconds"
    )


class _AllowAllPolicy:
    def evaluate(self, *, principal_id, motor_id, project_id, plan_id, task_id, action,
                 payload, request_digest):
        from scc_core.execution_policy import DispatchPolicyDecision

        return DispatchPolicyDecision(
            decision="ALLOW",
            policy_version="test-v1",
            limits={},
            expires_at=_future(),
        )


class _StubRuntime:
    runtime_name = "cayu"

    def submit(self, request):
        from scc_core.runtime import RuntimeSubmission

        return RuntimeSubmission("cayu", "cayu-task-1", "QUEUED")

    def inspect(self, runtime_execution_id):
        return {"id": runtime_execution_id, "status": "completed"}


class _Fixture:
    def __init__(self, tmp_path: Path):
        self.db = tmp_path / "scc.db"
        self.store = SQLiteStore(self.db)
        self.governance = ExecutionGovernanceStore(self.db)
        self.director = ProjectDirectorStore(self.db)
        self.dispatch = GovernedDispatchCoordinator(
            store=self.store,
            governance=self.governance,
            policy=_AllowAllPolicy(),
            runtime=_StubRuntime(),
            execution_enabled=True,
        )
        self.resolver = OperationAuthorityResolver(
            store=self.store,
            governance=self.governance,
            dispatch=self.dispatch,
        )

    def seed_authorized_submission(self):
        import sqlite3

        project = self.store.create_project("AuthorityTestProject")
        task = self.store.create_task(project.project_id, "AuthorityTestTask")
        objective = self.director.create_objective(
            project.project_id, "AuthorityTestObjective"
        )
        plan = self.director.create_plan_revision(
            objective.objective_id, [PlannedTask(task.task_id)]
        )
        plan = self.director.publish_plan_revision(plan.plan_id)
        operation = self.dispatch.dispatch(
            principal_id="actor-1",
            motor_id="motor-cayu-1",
            project_id=project.project_id,
            plan_id=plan.plan_id,
            task_id=task.task_id,
            action="scc.execute",
            payload={"x": 1},
            idempotency_key="idem-1",
        )
        with sqlite3.connect(self.db) as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                "SELECT intent_id FROM dispatch_intents "
                "WHERE project_id=? AND idempotency_key=?",
                (project.project_id, "idem-1"),
            ).fetchone()
        assert row is not None, "dispatch did not create a dispatch_intent"
        intent = self.governance.get_intent(row["intent_id"])
        return operation, intent


# --- happy path -------------------------------------------------------------

def test_resolver_returns_trusted_context_from_durable_records(tmp_path):
    fx = _Fixture(tmp_path)
    operation, intent = fx.seed_authorized_submission()

    context = fx.resolver.resolve(
        intent.runtime_execution_id, intent.runtime_name
    )

    assert context.operation_id == operation.operation_id
    assert context.project_id == intent.project_id
    assert context.task_id == intent.task_id
    assert context.actor_id == operation.actor_id
    assert context.action == operation.action
    assert context.payload_digest == operation.payload_digest
    assert context.runtime_execution_id == intent.runtime_execution_id


# --- authority failures -----------------------------------------------------

def test_resolver_rejects_missing_submission_started_event(tmp_path):
    """SCC governance_events is append-only: we cannot DELETE the event.

    Build a sibling DB that mirrors every table except the durable
    `execution.submission_started` row, then point the resolver at it.
    This simulates the real scenario (an intent that reached SUBMISSION_STARTED
    without its durable submission event) without violating append-only.
    """
    import sqlite3

    fx = _Fixture(tmp_path)
    _, intent = fx.seed_authorized_submission()

    # 1) Copia todas las tablas de fx.db a una DB hermana.
    sibling = tmp_path / "scc.no_submission_event.db"
    with sqlite3.connect(fx.db) as src_conn, sqlite3.connect(sibling) as dst_conn:
        # Esquema (CREATE TABLE, índices, triggers) sin datos
        for (sql,) in src_conn.execute(
            "SELECT sql FROM sqlite_master "
            "WHERE sql IS NOT NULL AND name NOT LIKE 'sqlite_%' "
            "ORDER BY type DESC, name"
        ):
            try:
                dst_conn.execute(sql)
            except sqlite3.OperationalError:
                # triggers/índices pueden depender del orden; se crean al final
                pass

        # Datos tabla por tabla, filtrando SOLO la fila problemática
        tables = [
            r[0]
            for r in src_conn.execute(
                "SELECT name FROM sqlite_master "
                "WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            )
        ]
        for table in tables:
            cols = [
                r[1]
                for r in src_conn.execute(f"PRAGMA table_info({table})")
            ]
            placeholders = ",".join("?" for _ in cols)
            rows = src_conn.execute(
                f"SELECT {','.join(cols)} FROM {table}"
            ).fetchall()
            for row in rows:
                if (
                    table == "governance_events"
                    and "execution.submission_started"
                    in (row[cols.index("event_type")],)
                ):
                    continue
                dst_conn.execute(
                    f"INSERT INTO {table} ({','.join(cols)}) "
                    f"VALUES ({placeholders})",
                    row,
                )
        dst_conn.commit()

    # 2) Apuntar el resolver del fixture a la DB hermana.
    store_s = SQLiteStore(sibling)
    gov_s = ExecutionGovernanceStore(sibling)
    dispatch_s = GovernedDispatchCoordinator(
        store=store_s,
        governance=gov_s,
        policy=_AllowAllPolicy(),
        runtime=_StubRuntime(),
        execution_enabled=True,
    )
    resolver_s = OperationAuthorityResolver(
        store=store_s, governance=gov_s, dispatch=dispatch_s,
    )

    with pytest.raises(AuthorityError, match="submission_started"):
        resolver_s.resolve(intent.runtime_execution_id, intent.runtime_name)

def test_resolver_rejects_revoked_authorization(tmp_path):
    fx = _Fixture(tmp_path)
    _, intent = fx.seed_authorized_submission()

    with sqlite3.connect(fx.db) as conn:
        conn.execute(
            "UPDATE execution_authorizations SET revoked_at=?, revocation_reason=? "
            "WHERE authorization_id=?",
            (_now(), "manual revoke", intent.authorization_id),
        )
        conn.commit()

    with pytest.raises(AuthorityError, match="revoked"):
        fx.resolver.resolve(intent.runtime_execution_id, intent.runtime_name)


def test_resolver_rejects_expired_authorization(tmp_path):
    fx = _Fixture(tmp_path)
    _, intent = fx.seed_authorized_submission()

    past = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat(
        timespec="microseconds"
    )
    with sqlite3.connect(fx.db) as conn:
        conn.execute(
            "UPDATE execution_authorizations SET expires_at=? "
            "WHERE authorization_id=?",
            (past, intent.authorization_id),
        )
        conn.commit()

    with pytest.raises(AuthorityError, match="expired"):
        fx.resolver.resolve(intent.runtime_execution_id, intent.runtime_name)


def test_resolver_rejects_deny_decision(tmp_path):
    fx = _Fixture(tmp_path)
    _, intent = fx.seed_authorized_submission()

    with sqlite3.connect(fx.db) as conn:
        conn.execute(
            "UPDATE execution_authorizations SET decision='DENY' "
            "WHERE authorization_id=?",
            (intent.authorization_id,),
        )
        conn.commit()

    with pytest.raises(AuthorityError, match="not 'ALLOW'"):
        fx.resolver.resolve(intent.runtime_execution_id, intent.runtime_name)


def test_resolver_rejects_digest_mismatch_between_request_and_intent(tmp_path):
    fx = _Fixture(tmp_path)
    operation, intent = fx.seed_authorized_submission()

    with sqlite3.connect(fx.db) as conn:
        conn.execute(
            "UPDATE operations SET payload_digest=? WHERE operation_id=?",
            ("sha256:" + "b" * 64, operation.operation_id),
        )
        conn.commit()

    with pytest.raises(AuthorityError):
        fx.resolver.resolve(intent.runtime_execution_id, intent.runtime_name)


def test_resolver_rejects_runtime_identity_mismatch(tmp_path):
    fx = _Fixture(tmp_path)
    _, intent = fx.seed_authorized_submission()

    with sqlite3.connect(fx.db) as conn:
        conn.execute(
            "UPDATE operations SET runtime_execution_id=? "
            "WHERE runtime_execution_id=?",
            ("cayu-other", intent.runtime_execution_id),
        )
        conn.commit()

    with pytest.raises(AuthorityError, match="runtime_execution_id"):
        fx.resolver.resolve(intent.runtime_execution_id, intent.runtime_name)


def test_resolver_rejects_unknown_runtime_identity(tmp_path):
    fx = _Fixture(tmp_path)
    fx.seed_authorized_submission()

    with pytest.raises(AuthorityError, match="No SCC dispatch intent"):
        fx.resolver.resolve("cayu-unknown", "cayu")


def test_resolver_rejects_cancelled_operation(tmp_path):
    fx = _Fixture(tmp_path)
    operation, intent = fx.seed_authorized_submission()

    with sqlite3.connect(fx.db) as conn:
        conn.execute(
            "UPDATE operations SET status=? WHERE operation_id=?",
            (OperationStatus.CANCELLED.value, operation.operation_id),
        )
        conn.commit()

    with pytest.raises(AuthorityError, match="not reconcilable"):
        fx.resolver.resolve(intent.runtime_execution_id, intent.runtime_name)
