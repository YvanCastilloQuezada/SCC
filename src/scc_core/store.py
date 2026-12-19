"""SQLite-backed canonical store for SCC's first vertical slice.

SQLite is the source of truth here. Runtime state is stored only as a
correlated observation; it never overwrites SCC's project/task authority.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

from .errors import ConflictError, InvalidTransitionError, NotFoundError, ValidationError
from .models import (
    Operation,
    OperationRequest,
    OperationStatus,
    Project,
    Task,
    TaskStatus,
    new_id,
    utc_now,
)

_ALLOWED_OPERATION_TRANSITIONS: dict[OperationStatus, set[OperationStatus]] = {
    OperationStatus.ACCEPTED: {
        OperationStatus.QUEUED, OperationStatus.RUNNING,
        OperationStatus.WAITING_APPROVAL, OperationStatus.WAITING_INPUT,
        OperationStatus.SUCCEEDED, OperationStatus.FAILED,
        OperationStatus.TIMED_OUT, OperationStatus.INTERRUPTED,
        OperationStatus.CANCELLED, OperationStatus.UNKNOWN,
    },
    OperationStatus.QUEUED: {
        OperationStatus.RUNNING, OperationStatus.CANCEL_REQUESTED,
        OperationStatus.FAILED, OperationStatus.INTERRUPTED, OperationStatus.UNKNOWN,
    },
    OperationStatus.RUNNING: {
        OperationStatus.WAITING_APPROVAL, OperationStatus.WAITING_INPUT,
        OperationStatus.PAUSE_REQUESTED, OperationStatus.CANCEL_REQUESTED,
        OperationStatus.SUCCEEDED, OperationStatus.FAILED,
        OperationStatus.TIMED_OUT, OperationStatus.INTERRUPTED, OperationStatus.UNKNOWN,
    },
    OperationStatus.WAITING_APPROVAL: {
        OperationStatus.QUEUED, OperationStatus.CANCELLED, OperationStatus.FAILED,
        OperationStatus.UNKNOWN,
    },
    OperationStatus.WAITING_INPUT: {
        OperationStatus.QUEUED, OperationStatus.CANCELLED, OperationStatus.FAILED,
        OperationStatus.UNKNOWN,
    },
    OperationStatus.PAUSE_REQUESTED: {
        OperationStatus.PAUSED, OperationStatus.RUNNING, OperationStatus.FAILED,
        OperationStatus.UNKNOWN,
    },
    OperationStatus.PAUSED: {
        OperationStatus.QUEUED, OperationStatus.CANCEL_REQUESTED,
        OperationStatus.FAILED, OperationStatus.UNKNOWN,
    },
    OperationStatus.CANCEL_REQUESTED: {
        OperationStatus.CANCELLED, OperationStatus.RUNNING,
        OperationStatus.FAILED, OperationStatus.UNKNOWN,
    },
    OperationStatus.UNKNOWN: {
        OperationStatus.QUEUED, OperationStatus.RUNNING, OperationStatus.CANCELLED,
        OperationStatus.FAILED, OperationStatus.SUCCEEDED,
    },
    OperationStatus.INTERRUPTED: {
        OperationStatus.QUEUED, OperationStatus.RUNNING,
        OperationStatus.CANCELLED, OperationStatus.FAILED, OperationStatus.UNKNOWN,
    },
    OperationStatus.SUCCEEDED: set(),
    OperationStatus.FAILED: set(),
    OperationStatus.TIMED_OUT: set(),
    OperationStatus.CANCELLED: set(),
}


class SQLiteStore:
    SCHEMA_VERSION = 1

    def __init__(self, database: str | Path) -> None:
        self.database = str(database)
        if self.database != ":memory:":
            Path(self.database).expanduser().parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.database, timeout=10.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 10000")
        if self.database != ":memory:":
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA synchronous = FULL")
        return conn

    def _initialize(self) -> None:
        with closing(self._connect()) as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS schema_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS projects (
                    project_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    description TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS tasks (
                    task_id TEXT PRIMARY KEY,
                    project_id TEXT NOT NULL REFERENCES projects(project_id),
                    title TEXT NOT NULL,
                    description TEXT NOT NULL,
                    status TEXT NOT NULL,
                    priority INTEGER NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_tasks_project ON tasks(project_id);
                CREATE TABLE IF NOT EXISTS operations (
                    operation_id TEXT PRIMARY KEY,
                    idempotency_key TEXT NOT NULL,
                    project_id TEXT NOT NULL REFERENCES projects(project_id),
                    task_id TEXT NOT NULL REFERENCES tasks(task_id),
                    actor_id TEXT NOT NULL,
                    action TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    payload_digest TEXT NOT NULL,
                    status TEXT NOT NULL,
                    runtime_name TEXT,
                    runtime_execution_id TEXT,
                    error_code TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE(project_id, idempotency_key)
                );
                CREATE INDEX IF NOT EXISTS idx_operations_status ON operations(status);
                CREATE INDEX IF NOT EXISTS idx_operations_runtime_execution_id
                    ON operations(runtime_execution_id);
                CREATE TABLE IF NOT EXISTS audit_events (
                    event_id TEXT PRIMARY KEY,
                    aggregate_type TEXT NOT NULL,
                    aggregate_id TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    occurred_at TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_events_aggregate
                    ON audit_events(aggregate_type, aggregate_id, occurred_at);
            """)
            conn.execute(
                "INSERT OR IGNORE INTO schema_meta(key, value) VALUES('schema_version', ?)",
                (str(self.SCHEMA_VERSION),),
            )
            version = conn.execute(
                "SELECT value FROM schema_meta WHERE key='schema_version'"
            ).fetchone()["value"]
            if int(version) != self.SCHEMA_VERSION:
                raise RuntimeError(
                    f"Unsupported database schema {version}; expected {self.SCHEMA_VERSION}"
                )

    @staticmethod
    def digest_payload(payload: dict[str, Any]) -> str:
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        return hashlib.sha256(encoded.encode("utf-8")).hexdigest()

    def create_project(self, name: str, description: str = "") -> Project:
        if not name.strip():
            raise ValidationError("Project name cannot be empty")
        project = Project(new_id("prj"), name.strip(), description, "ACTIVE", utc_now())
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "INSERT INTO projects VALUES(?,?,?,?,?)",
                (project.project_id, project.name, project.description,
                 project.status, project.created_at),
            )
            self._insert_event(conn, "project", project.project_id, "project.created",
                               {"name": project.name})
            conn.commit()
        return project

    def create_task(
        self, project_id: str, title: str, description: str = "", priority: int = 50
    ) -> Task:
        if not title.strip():
            raise ValidationError("Task title cannot be empty")
        if not 0 <= priority <= 100:
            raise ValidationError("Priority must be between 0 and 100")
        task = Task(new_id("tsk"), project_id, title.strip(), description,
                    TaskStatus.BACKLOG, priority, utc_now())
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            if conn.execute("SELECT 1 FROM projects WHERE project_id=?",
                            (project_id,)).fetchone() is None:
                raise NotFoundError(f"Project not found: {project_id}")
            conn.execute(
                "INSERT INTO tasks VALUES(?,?,?,?,?,?,?)",
                (task.task_id, task.project_id, task.title, task.description,
                 task.status.value, task.priority, task.created_at),
            )
            self._insert_event(conn, "task", task.task_id, "task.created",
                               {"project_id": project_id, "title": task.title})
            conn.commit()
        return task

    @staticmethod
    def _validate_page(limit: int, offset: int) -> None:
        if not 1 <= limit <= 500:
            raise ValidationError("limit must be between 1 and 500")
        if offset < 0:
            raise ValidationError("offset cannot be negative")

    def list_projects(self, *, limit: int = 100, offset: int = 0) -> list[Project]:
        self._validate_page(limit, offset)
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT * FROM projects ORDER BY created_at, project_id LIMIT ? OFFSET ?",
                (limit, offset),
            ).fetchall()
        return [Project(row["project_id"], row["name"], row["description"],
                        row["status"], row["created_at"]) for row in rows]

    def list_tasks(
        self, *, project_id: str | None = None, status: TaskStatus | None = None,
        limit: int = 100, offset: int = 0,
    ) -> list[Task]:
        self._validate_page(limit, offset)
        clauses: list[str] = []
        params: list[Any] = []
        if project_id is not None:
            clauses.append("project_id=?")
            params.append(project_id)
        if status is not None:
            clauses.append("status=?")
            params.append(status.value)
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        params.extend([limit, offset])
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT * FROM tasks" + where +
                " ORDER BY priority DESC, created_at, task_id LIMIT ? OFFSET ?",
                params,
            ).fetchall()
        return [Task(row["task_id"], row["project_id"], row["title"],
                     row["description"], TaskStatus(row["status"]),
                     row["priority"], row["created_at"]) for row in rows]

    def list_operations(
        self, *, project_id: str | None = None, task_id: str | None = None,
        status: OperationStatus | None = None, limit: int = 100, offset: int = 0,
    ) -> list[Operation]:
        self._validate_page(limit, offset)
        clauses: list[str] = []
        params: list[Any] = []
        if project_id is not None:
            clauses.append("project_id=?")
            params.append(project_id)
        if task_id is not None:
            clauses.append("task_id=?")
            params.append(task_id)
        if status is not None:
            clauses.append("status=?")
            params.append(status.value)
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        params.extend([limit, offset])
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT * FROM operations" + where +
                " ORDER BY created_at DESC, operation_id LIMIT ? OFFSET ?",
                params,
            ).fetchall()
        return [self._operation(row) for row in rows]

    def get_project(self, project_id: str) -> Project:
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT * FROM projects WHERE project_id=?", (project_id,)
            ).fetchone()
        if row is None:
            raise NotFoundError(f"Project not found: {project_id}")
        return Project(row["project_id"], row["name"], row["description"],
                       row["status"], row["created_at"])

    def get_task(self, task_id: str) -> Task:
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT * FROM tasks WHERE task_id=?", (task_id,)
            ).fetchone()
        if row is None:
            raise NotFoundError(f"Task not found: {task_id}")
        return Task(row["task_id"], row["project_id"], row["title"],
                    row["description"], TaskStatus(row["status"]),
                    row["priority"], row["created_at"])

    @classmethod
    def digest_operation_request(cls, request: OperationRequest) -> str:
        return cls.digest_payload({
            "project_id": request.project_id,
            "task_id": request.task_id,
            "actor_id": request.actor_id,
            "action": request.action,
            "payload": request.payload,
        })

    def create_operation(self, request: OperationRequest) -> tuple[Operation, bool]:
        if request.payload_digest != self.digest_operation_request(request):
            raise ValidationError("Operation payload digest does not match request content")
        if not request.idempotency_key.strip():
            raise ValidationError("idempotency_key cannot be empty")
        if not request.actor_id.strip():
            raise ValidationError("actor_id cannot be empty")
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            task = conn.execute(
                "SELECT project_id FROM tasks WHERE task_id=?", (request.task_id,)
            ).fetchone()
            if task is None or task["project_id"] != request.project_id:
                raise NotFoundError("Task does not exist in the requested project")
            existing = conn.execute(
                "SELECT * FROM operations WHERE project_id=? AND idempotency_key=?",
                (request.project_id, request.idempotency_key),
            ).fetchone()
            if existing is not None:
                if existing["payload_digest"] != request.payload_digest:
                    raise ConflictError("Idempotency key reused with a different payload")
                conn.commit()
                return self._operation(existing), False
            now = utc_now()
            conn.execute(
                """INSERT INTO operations(
                    operation_id,idempotency_key,project_id,task_id,actor_id,action,
                    payload_json,payload_digest,status,runtime_name,runtime_execution_id,
                    error_code,created_at,updated_at
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (request.operation_id, request.idempotency_key, request.project_id,
                 request.task_id, request.actor_id, request.action,
                 json.dumps(request.payload, sort_keys=True, ensure_ascii=False),
                 request.payload_digest, OperationStatus.ACCEPTED.value,
                 None, None, None, now, now),
            )
            self._insert_event(conn, "operation", request.operation_id, "operation.accepted",
                               {"task_id": request.task_id, "actor_id": request.actor_id,
                                "payload_digest": request.payload_digest})
            row = conn.execute(
                "SELECT * FROM operations WHERE operation_id=?", (request.operation_id,)
            ).fetchone()
            conn.commit()
            return self._operation(row), True

    def transition_operation(
        self,
        operation_id: str,
        status: OperationStatus,
        *,
        runtime_name: str | None = None,
        runtime_execution_id: str | None = None,
        error_code: str | None = None,
    ) -> Operation:
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM operations WHERE operation_id=?", (operation_id,)
            ).fetchone()
            if row is None:
                raise NotFoundError(f"Operation not found: {operation_id}")
            current = OperationStatus(row["status"])
            if status != current and status not in _ALLOWED_OPERATION_TRANSITIONS[current]:
                raise InvalidTransitionError(f"Illegal operation transition: {current} -> {status}")
            now = utc_now()
            conn.execute(
                """UPDATE operations SET status=?, runtime_name=COALESCE(?,runtime_name),
                   runtime_execution_id=COALESCE(?,runtime_execution_id),
                   error_code=?, updated_at=? WHERE operation_id=?""",
                (status.value, runtime_name, runtime_execution_id, error_code, now, operation_id),
            )
            self._insert_event(conn, "operation", operation_id, "operation.state_changed",
                               {"from": current.value, "to": status.value,
                                "runtime_name": runtime_name,
                                "runtime_execution_id": runtime_execution_id,
                                "error_code": error_code})
            updated = conn.execute(
                "SELECT * FROM operations WHERE operation_id=?", (operation_id,)
            ).fetchone()
            conn.commit()
            return self._operation(updated)

    def get_operation_by_idempotency_key(
        self, project_id: str, idempotency_key: str
    ) -> Operation:
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT * FROM operations WHERE project_id=? AND idempotency_key=?",
                (project_id, idempotency_key),
            ).fetchone()
        if row is None:
            raise NotFoundError("Operation not found for idempotency key")
        return self._operation(row)

    def get_operation(self, operation_id: str) -> Operation:
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT * FROM operations WHERE operation_id=?", (operation_id,)
            ).fetchone()
        if row is None:
            raise NotFoundError(f"Operation not found: {operation_id}")
        return self._operation(row)

    def get_operation_request(self, operation_id: str) -> OperationRequest:
        """Rehydrate the exact persisted dispatch request, including its payload."""
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT * FROM operations WHERE operation_id=?", (operation_id,)
            ).fetchone()
        if row is None:
            raise NotFoundError(f"Operation not found: {operation_id}")
        try:
            payload = json.loads(row["payload_json"])
        except (TypeError, json.JSONDecodeError):
            raise ValidationError("Persisted operation payload is not valid JSON") from None
        if not isinstance(payload, dict):
            raise ValidationError("Persisted operation payload must be an object")
        request = OperationRequest(
            operation_id=row["operation_id"],
            idempotency_key=row["idempotency_key"],
            project_id=row["project_id"],
            task_id=row["task_id"],
            actor_id=row["actor_id"],
            action=row["action"],
            payload=payload,
            payload_digest=row["payload_digest"],
            created_at=row["created_at"],
        )
        if request.payload_digest != self.digest_operation_request(request):
            raise ValidationError("Persisted operation request digest is invalid")
        return request

    def get_operation_by_runtime_execution_id(
        self, runtime_execution_id: str
    ) -> Operation:
        """Resolve one SCC operation from its persisted runtime correlation ID."""
        if not isinstance(runtime_execution_id, str) or not runtime_execution_id.strip():
            raise ValidationError("runtime_execution_id cannot be empty")
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT * FROM operations WHERE runtime_execution_id=? "
                "ORDER BY created_at, operation_id LIMIT 2",
                (runtime_execution_id.strip(),),
            ).fetchall()
        if not rows:
            raise NotFoundError(
                f"Operation not found for runtime execution: {runtime_execution_id}"
            )
        if len(rows) != 1:
            raise ConflictError(
                "Runtime execution ID is correlated to multiple SCC operations"
            )
        return self._operation(rows[0])

    def get_operation_request(self, operation_id: str) -> OperationRequest:
        """Recover the exact durable request for an idempotent runtime resubmission."""
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT * FROM operations WHERE operation_id=?", (operation_id,)
            ).fetchone()
        if row is None:
            raise NotFoundError(f"Operation not found: {operation_id}")
        request = OperationRequest(
            operation_id=row["operation_id"],
            idempotency_key=row["idempotency_key"],
            project_id=row["project_id"],
            task_id=row["task_id"],
            actor_id=row["actor_id"],
            action=row["action"],
            payload=json.loads(row["payload_json"]),
            payload_digest=row["payload_digest"],
            created_at=row["created_at"],
        )
        if request.payload_digest != self.digest_operation_request(request):
            raise ValidationError("Persisted operation request failed its digest check")
        return request

    def record_event(
        self, aggregate_type: str, aggregate_id: str,
        event_type: str, payload: dict[str, Any]
    ) -> None:
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            self._insert_event(conn, aggregate_type, aggregate_id, event_type, payload)
            conn.commit()

    def get_events(self, aggregate_type: str, aggregate_id: str) -> list[dict[str, Any]]:
        with closing(self._connect()) as conn:
            rows = conn.execute(
                """SELECT * FROM audit_events WHERE aggregate_type=? AND aggregate_id=?
                   ORDER BY occurred_at, event_id""",
                (aggregate_type, aggregate_id),
            ).fetchall()
        return [{
            "event_id": row["event_id"], "aggregate_type": row["aggregate_type"],
            "aggregate_id": row["aggregate_id"], "event_type": row["event_type"],
            "occurred_at": row["occurred_at"], "payload": json.loads(row["payload_json"]),
        } for row in rows]

    @staticmethod
    def _insert_event(
        conn: sqlite3.Connection, aggregate_type: str, aggregate_id: str,
        event_type: str, payload: dict[str, Any]
    ) -> None:
        conn.execute(
            "INSERT INTO audit_events VALUES(?,?,?,?,?,?)",
            (new_id("evt"), aggregate_type, aggregate_id, event_type, utc_now(),
             json.dumps(payload, sort_keys=True, ensure_ascii=False)),
        )

    @staticmethod
    def _operation(row: sqlite3.Row) -> Operation:
        return Operation(
            operation_id=row["operation_id"], idempotency_key=row["idempotency_key"],
            project_id=row["project_id"], task_id=row["task_id"], actor_id=row["actor_id"],
            action=row["action"], status=OperationStatus(row["status"]),
            payload_digest=row["payload_digest"], runtime_name=row["runtime_name"],
            runtime_execution_id=row["runtime_execution_id"], created_at=row["created_at"],
            updated_at=row["updated_at"], error_code=row["error_code"],
        )
