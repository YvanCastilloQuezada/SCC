"""Project access control owned by SCC governance.

Membership grants are explicit, project-scoped and stored in SCC's canonical
SQLite database. This module does not authenticate principals; callers must
supply identities from a trusted resolver.
"""
from __future__ import annotations

import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from .errors import AuthorizationError, ConflictError, NotFoundError, ValidationError
from .models import Project, new_id, utc_now

_ROLES = frozenset({"OWNER", "ADMIN", "EDITOR", "VIEWER"})

@dataclass(frozen=True, slots=True)
class ProjectAccessGrant:
    grant_id: str
    project_id: str
    principal_id: str
    role: str
    granted_by: str
    created_at: str
    revoked_at: str | None

class ProjectAccessStore:
    """Explicit project membership ACL; no implicit access from session binding."""
    def __init__(self, database: str | Path) -> None:
        self.database = str(database)
        if self.database == ":memory:":
            raise ValidationError("ProjectAccessStore requires the canonical file-backed SCC database")
        Path(self.database).expanduser().parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self):
        conn = sqlite3.connect(self.database, timeout=10.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=10000")
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=FULL")
        return conn

    def _initialize(self):
        with closing(self._connect()) as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS project_access_grants (
                    grant_id TEXT PRIMARY KEY,
                    project_id TEXT NOT NULL REFERENCES projects(project_id),
                    principal_id TEXT NOT NULL,
                    role TEXT NOT NULL CHECK(role IN ('OWNER','ADMIN','EDITOR','VIEWER')),
                    granted_by TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    revoked_at TEXT,
                    CHECK(length(trim(principal_id)) BETWEEN 1 AND 256)
                );
                CREATE UNIQUE INDEX IF NOT EXISTS uq_active_project_principal
                    ON project_access_grants(project_id,principal_id)
                    WHERE revoked_at IS NULL;
                CREATE INDEX IF NOT EXISTS idx_project_access_principal
                    ON project_access_grants(principal_id,project_id,revoked_at);
                CREATE TABLE IF NOT EXISTS project_access_events (
                    event_id TEXT PRIMARY KEY,
                    grant_id TEXT NOT NULL,
                    project_id TEXT NOT NULL,
                    principal_id TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    actor_id TEXT NOT NULL,
                    occurred_at TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                );
                CREATE TRIGGER IF NOT EXISTS project_access_events_no_update
                BEFORE UPDATE ON project_access_events
                BEGIN SELECT RAISE(ABORT, 'project access events are append-only'); END;
                CREATE TRIGGER IF NOT EXISTS project_access_events_no_delete
                BEFORE DELETE ON project_access_events
                BEGIN SELECT RAISE(ABORT, 'project access events are append-only'); END;
            """)

    @staticmethod
    def _principal(value: str) -> str:
        if (not isinstance(value, str) or not value.strip() or len(value.strip()) > 256
                or any(ord(ch) < 32 or ord(ch) == 127 for ch in value)):
            raise ValidationError("principal_id must contain 1..256 printable characters")
        return value.strip()

    @staticmethod
    def _role(value: str) -> str:
        if not isinstance(value, str) or value not in _ROLES:
            raise ValidationError("unsupported project access role")
        return value

    @staticmethod
    def _record(row):
        return ProjectAccessGrant(row["grant_id"], row["project_id"], row["principal_id"],
                                  row["role"], row["granted_by"], row["created_at"], row["revoked_at"])

    @staticmethod
    def _event(conn, grant, event_type, actor_id, payload_json="{}"):
        conn.execute("""INSERT INTO project_access_events
            (event_id,grant_id,project_id,principal_id,event_type,actor_id,occurred_at,payload_json)
            VALUES(?,?,?,?,?,?,?,?)""",
            (new_id("pae"), grant["grant_id"], grant["project_id"], grant["principal_id"],
             event_type, actor_id, utc_now(), payload_json))

    def grant_access(self, *, project_id, principal_id, role, granted_by):
        import json
        principal_id, granted_by, role = self._principal(principal_id), self._principal(granted_by), self._role(role)
        if not isinstance(project_id, str) or not project_id.strip():
            raise ValidationError("project_id must be a non-empty string")
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                if conn.execute("SELECT 1 FROM projects WHERE project_id=?", (project_id,)).fetchone() is None:
                    raise NotFoundError("SCC project not found")
                existing = conn.execute("""SELECT * FROM project_access_grants
                    WHERE project_id=? AND principal_id=? AND revoked_at IS NULL""",
                    (project_id, principal_id)).fetchone()
                if existing:
                    if existing["role"] == role:
                        conn.commit()
                        return self._record(existing)
                    raise ConflictError("active project access grant already exists")
                grant = {"grant_id":new_id("pag"),"project_id":project_id,"principal_id":principal_id,
                         "role":role,"granted_by":granted_by,"created_at":utc_now(),"revoked_at":None}
                conn.execute("""INSERT INTO project_access_grants
                    (grant_id,project_id,principal_id,role,granted_by,created_at,revoked_at)
                    VALUES(?,?,?,?,?,?,NULL)""",
                    (grant["grant_id"],project_id,principal_id,role,granted_by,grant["created_at"]))
                self._event(conn,grant,"PROJECT_ACCESS_GRANTED",granted_by,
                            json.dumps({"role":role},sort_keys=True))
                conn.commit()
                return ProjectAccessGrant(**grant)
            except Exception:
                if conn.in_transaction: conn.rollback()
                raise

    def revoke_access(self, *, project_id, principal_id, revoked_by):
        principal_id, revoked_by = self._principal(principal_id), self._principal(revoked_by)
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute("""SELECT * FROM project_access_grants
                    WHERE project_id=? AND principal_id=? AND revoked_at IS NULL""",
                    (project_id,principal_id)).fetchone()
                if row is None: raise NotFoundError("active project access grant not found")
                if row["role"] == "OWNER": raise AuthorizationError("project owner access cannot be revoked")
                conn.execute("UPDATE project_access_grants SET revoked_at=? WHERE grant_id=?",
                             (utc_now(),row["grant_id"]))
                self._event(conn,dict(row),"PROJECT_ACCESS_REVOKED",revoked_by)
                conn.commit()
            except Exception:
                if conn.in_transaction: conn.rollback()
                raise

    def project_exists(self, *, project_id: str) -> bool:
        if not isinstance(project_id, str) or not project_id.strip():
            raise ValidationError("project_id must be a non-empty string")
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT 1 FROM projects WHERE project_id=?",
                (project_id,),
            ).fetchone()
        return row is not None

    def require_project_exists(self, *, project_id: str) -> None:
        if not self.project_exists(project_id=project_id):
            raise NotFoundError("SCC project not found")

    def has_access(self, *, project_id, principal_id, minimum_role="VIEWER"):
        principal_id, minimum_role = self._principal(principal_id), self._role(minimum_role)
        ranks={"VIEWER":1,"EDITOR":2,"ADMIN":3,"OWNER":4}
        with closing(self._connect()) as conn:
            row=conn.execute("""SELECT role FROM project_access_grants
                WHERE project_id=? AND principal_id=? AND revoked_at IS NULL""",
                (project_id,principal_id)).fetchone()
        return bool(row and ranks[row["role"]] >= ranks[minimum_role])

    def require_access(self, *, project_id, principal_id, minimum_role="VIEWER"):
        if not self.has_access(project_id=project_id,principal_id=principal_id,minimum_role=minimum_role):
            raise AuthorizationError("principal lacks required project access")


    def create_project_with_owner(self, *, name: str, description: str = "",
                                  owner_principal_id: str) -> Project:
        """Atomically create a project and its initial trusted OWNER grant."""
        import json
        owner = self._principal(owner_principal_id)
        if not isinstance(name, str) or not name.strip() or len(name) > 256:
            raise ValidationError("project name must contain 1..256 characters")
        if not isinstance(description, str) or len(description) > 4000:
            raise ValidationError("project description is invalid or too long")
        project = Project(new_id("prj"), name.strip(), description, "ACTIVE", utc_now())
        grant = {
            "grant_id": new_id("pag"),
            "project_id": project.project_id,
            "principal_id": owner,
            "role": "OWNER",
            "granted_by": owner,
            "created_at": utc_now(),
            "revoked_at": None,
        }
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                conn.execute(
                    "INSERT INTO projects VALUES(?,?,?,?,?)",
                    (project.project_id, project.name, project.description,
                     project.status, project.created_at),
                )
                conn.execute(
                    "INSERT INTO audit_events VALUES(?,?,?,?,?,?)",
                    (new_id("evt"), "project", project.project_id, "project.created",
                     project.created_at,
                     json.dumps({"name": project.name}, sort_keys=True, ensure_ascii=False)),
                )
                conn.execute(
                    """INSERT INTO project_access_grants
                       (grant_id,project_id,principal_id,role,granted_by,created_at,revoked_at)
                       VALUES(?,?,?,?,?,?,NULL)""",
                    (grant["grant_id"], grant["project_id"], owner, "OWNER",
                     owner, grant["created_at"]),
                )
                self._event(conn, grant, "PROJECT_ACCESS_GRANTED", owner,
                            json.dumps({"role": "OWNER", "bootstrap": True}, sort_keys=True))
                conn.commit()
            except Exception:
                if conn.in_transaction:
                    conn.rollback()
                raise
        return project


    def list_accessible_project_ids(self, *, principal_id, limit=100):
        principal_id=self._principal(principal_id)
        if isinstance(limit,bool) or not isinstance(limit,int) or not 1 <= limit <= 500:
            raise ValidationError("limit must be between 1 and 500")
        with closing(self._connect()) as conn:
            rows=conn.execute("""SELECT project_id FROM project_access_grants
                WHERE principal_id=? AND revoked_at IS NULL ORDER BY created_at,project_id LIMIT ?""",
                (principal_id,limit)).fetchall()
        return [row["project_id"] for row in rows]
