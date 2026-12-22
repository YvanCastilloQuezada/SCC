"""Immutable persistence for SCC Project Context Snapshot v1."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

from .errors import ConflictError, NotFoundError, ValidationError
from .project_context_snapshot import canonical_json, verify_snapshot_digest
from .store import SQLiteStore


class ProjectContextSnapshotStore:
    """Persist approved-input snapshots without allowing in-place mutation."""

    def __init__(self, database: str | Path) -> None:
        self.database = str(database)
        if self.database != ":memory:":
            Path(self.database).expanduser().parent.mkdir(parents=True, exist_ok=True)
        SQLiteStore(self.database)
        with closing(self._connect()) as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS project_context_snapshots (
                    snapshot_id TEXT PRIMARY KEY,
                    project_id TEXT NOT NULL,
                    principal_id TEXT NOT NULL,
                    idempotency_key TEXT NOT NULL,
                    snapshot_digest TEXT NOT NULL,
                    snapshot_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    UNIQUE(project_id, idempotency_key)
                );
                CREATE INDEX IF NOT EXISTS idx_project_context_snapshot_scope
                    ON project_context_snapshots(project_id, principal_id, created_at);
                CREATE TRIGGER IF NOT EXISTS project_context_snapshots_no_update
                    BEFORE UPDATE ON project_context_snapshots
                    BEGIN SELECT RAISE(ABORT, 'project context snapshots are immutable'); END;
                CREATE TRIGGER IF NOT EXISTS project_context_snapshots_no_delete
                    BEFORE DELETE ON project_context_snapshots
                    BEGIN SELECT RAISE(ABORT, 'project context snapshots are immutable'); END;
                """
            )

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.database, timeout=10.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=10000")
        if self.database != ":memory:":
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=FULL")
        return conn

    @staticmethod
    def _validate(snapshot: dict[str, Any]) -> tuple[str, str, str, str, str, str]:
        if not isinstance(snapshot, dict) or not verify_snapshot_digest(snapshot):
            raise ValidationError("Project Context Snapshot digest is invalid")
        request = snapshot.get("request")
        project = snapshot.get("project")
        if not isinstance(request, dict) or not isinstance(project, dict):
            raise ValidationError("Project Context Snapshot scope is invalid")
        values = (
            snapshot.get("snapshot_id"),
            project.get("project_id"),
            request.get("principal_id"),
            request.get("idempotency_key"),
            snapshot.get("snapshot_digest"),
            snapshot.get("expires_at"),
        )
        if any(not isinstance(value, str) or not value.strip() for value in values):
            raise ValidationError("Project Context Snapshot identity fields are required")
        if not values[4].startswith("sha256:"):
            raise ValidationError("Project Context Snapshot digest format is invalid")
        if not isinstance(snapshot.get("created_at"), str) or not snapshot["created_at"].strip():
            raise ValidationError("Project Context Snapshot created_at is required")
        return values

    def save(self, snapshot: dict[str, Any]) -> dict[str, Any]:
        snapshot_id, project_id, principal_id, idempotency_key, digest, expires_at = self._validate(snapshot)
        encoded = canonical_json(snapshot)
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            existing = conn.execute(
                """SELECT principal_id,snapshot_digest,snapshot_json
                   FROM project_context_snapshots
                   WHERE project_id=? AND idempotency_key=?""",
                (project_id, idempotency_key),
            ).fetchone()
            if existing is not None:
                if existing["principal_id"] != principal_id or existing["snapshot_digest"] != digest:
                    raise ConflictError("Snapshot idempotency key is already bound to another principal or content")
                conn.commit()
                return json.loads(existing["snapshot_json"])
            conn.execute(
                """INSERT INTO project_context_snapshots(
                    snapshot_id,project_id,principal_id,idempotency_key,
                    snapshot_digest,snapshot_json,created_at,expires_at
                ) VALUES(?,?,?,?,?,?,?,?)""",
                (snapshot_id, project_id, principal_id, idempotency_key, digest,
                 encoded, snapshot["created_at"], expires_at),
            )
            conn.commit()
        return json.loads(encoded)

    def get(self, *, snapshot_id: str, project_id: str, principal_id: str) -> dict[str, Any]:
        if any(not isinstance(value, str) or not value.strip()
               for value in (snapshot_id, project_id, principal_id)):
            raise ValidationError("snapshot_id, project_id and principal_id are required")
        with closing(self._connect()) as conn:
            row = conn.execute(
                """SELECT snapshot_json,snapshot_digest FROM project_context_snapshots
                   WHERE snapshot_id=? AND project_id=? AND principal_id=?""",
                (snapshot_id, project_id, principal_id),
            ).fetchone()
        if row is None:
            raise NotFoundError("Project Context Snapshot not found")
        snapshot = json.loads(row["snapshot_json"])
        if snapshot.get("snapshot_digest") != row["snapshot_digest"] or not verify_snapshot_digest(snapshot):
            raise ValidationError("Persisted Project Context Snapshot failed integrity verification")
        return snapshot

    def get_for_project(self, *, snapshot_id: str, project_id: str) -> dict[str, Any]:
        """Read an immutable Snapshot after the API layer has enforced project ACL."""
        if any(not isinstance(value, str) or not value.strip()
               for value in (snapshot_id, project_id)):
            raise ValidationError("snapshot_id and project_id are required")
        with closing(self._connect()) as conn:
            row = conn.execute(
                """SELECT snapshot_json,snapshot_digest FROM project_context_snapshots
                   WHERE snapshot_id=? AND project_id=?""",
                (snapshot_id, project_id),
            ).fetchone()
        if row is None:
            raise NotFoundError("Project Context Snapshot not found")
        snapshot = json.loads(row["snapshot_json"])
        if snapshot.get("snapshot_digest") != row["snapshot_digest"] or not verify_snapshot_digest(snapshot):
            raise ValidationError("Persisted Project Context Snapshot failed integrity verification")
        return snapshot

    def get_by_idempotency_key(
        self, *, project_id: str, principal_id: str, idempotency_key: str
    ) -> dict[str, Any] | None:
        if any(not isinstance(value, str) or not value.strip()
               for value in (project_id, principal_id, idempotency_key)):
            raise ValidationError("project_id, principal_id and idempotency_key are required")
        with closing(self._connect()) as conn:
            row = conn.execute(
                """SELECT snapshot_json,snapshot_digest FROM project_context_snapshots
                   WHERE project_id=? AND principal_id=? AND idempotency_key=?""",
                (project_id, principal_id, idempotency_key),
            ).fetchone()
        if row is None:
            return None
        snapshot = json.loads(row["snapshot_json"])
        if snapshot.get("snapshot_digest") != row["snapshot_digest"] or not verify_snapshot_digest(snapshot):
            raise ValidationError("Persisted Project Context Snapshot failed integrity verification")
        return snapshot
