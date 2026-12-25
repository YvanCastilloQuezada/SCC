"""Persistent Project Director records owned by SCC.

This module stores objectives and immutable published plan revisions in the
same SQLite database as the SCC core. It does not dispatch or execute tasks.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from .errors import ConflictError, NotFoundError, ValidationError
from .models import new_id, utc_now
from .planning import DependencyPlanner, PlannedTask
from .lifecycle_stages import require_lifecycle_stage_id


@dataclass(frozen=True, slots=True)
class Objective:
    objective_id: str
    project_id: str
    title: str
    description: str
    status: str
    created_at: str


@dataclass(frozen=True, slots=True)
class ProjectBaseline:
    baseline_id: str
    project_id: str
    revision: int
    content: dict
    content_digest: str
    created_by: str
    created_at: str


@dataclass(frozen=True, slots=True)
class ApprovedProjectBaseline:
    baseline_id: str
    project_id: str
    revision: int
    content: dict
    content_digest: str
    created_by: str
    created_at: str
    approved_by: str
    approved_at: str
    approval_ref: str


@dataclass(frozen=True, slots=True)
class PlanRevision:
    plan_id: str
    objective_id: str
    project_id: str
    revision: int
    status: str
    created_at: str
    published_at: str | None
    ordered_task_ids: tuple[str, ...]
    waves: tuple[tuple[str, ...], ...]
    dependency_count: int


class ProjectDirectorStore:
    """Transactional persistence for SCC objectives and versioned plans."""

    DIRECTOR_SCHEMA_VERSION = 1

    def __init__(self, database: str | Path) -> None:
        self.database = str(database)
        if self.database != ":memory:":
            Path(self.database).expanduser().parent.mkdir(parents=True, exist_ok=True)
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
                CREATE TABLE IF NOT EXISTS director_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS project_baseline_revisions (
                    baseline_id TEXT PRIMARY KEY,
                    project_id TEXT NOT NULL REFERENCES projects(project_id),
                    revision INTEGER NOT NULL CHECK(revision > 0),
                    content_json TEXT NOT NULL,
                    content_digest TEXT NOT NULL,
                    created_by TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    UNIQUE(project_id, revision),
                    UNIQUE(project_id, baseline_id)
                );
                CREATE TRIGGER IF NOT EXISTS project_baseline_revisions_no_update
                BEFORE UPDATE ON project_baseline_revisions
                BEGIN SELECT RAISE(ABORT, 'project baseline revisions are immutable'); END;
                CREATE TRIGGER IF NOT EXISTS project_baseline_revisions_no_delete
                BEFORE DELETE ON project_baseline_revisions
                BEGIN SELECT RAISE(ABORT, 'project baseline revisions are immutable'); END;
                CREATE TABLE IF NOT EXISTS project_baseline_approvals (
                    approval_ref TEXT PRIMARY KEY,
                    project_id TEXT NOT NULL,
                    baseline_id TEXT NOT NULL,
                    approved_by TEXT NOT NULL,
                    approved_at TEXT NOT NULL,
                    UNIQUE(project_id, baseline_id),
                    FOREIGN KEY(project_id, baseline_id)
                        REFERENCES project_baseline_revisions(project_id, baseline_id)
                );
                CREATE TRIGGER IF NOT EXISTS project_baseline_approvals_no_update
                BEFORE UPDATE ON project_baseline_approvals
                BEGIN SELECT RAISE(ABORT, 'project baseline approvals are append-only'); END;
                CREATE TRIGGER IF NOT EXISTS project_baseline_approvals_no_delete
                BEFORE DELETE ON project_baseline_approvals
                BEGIN SELECT RAISE(ABORT, 'project baseline approvals are append-only'); END;
                CREATE TABLE IF NOT EXISTS objectives (
                    objective_id TEXT PRIMARY KEY,
                    project_id TEXT NOT NULL REFERENCES projects(project_id),
                    title TEXT NOT NULL,
                    description TEXT NOT NULL,
                    status TEXT NOT NULL CHECK(status IN ('ACTIVE','COMPLETED','CANCELLED')),
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_objectives_project
                    ON objectives(project_id, created_at);
                CREATE TABLE IF NOT EXISTS plan_revisions (
                    plan_id TEXT PRIMARY KEY,
                    objective_id TEXT NOT NULL REFERENCES objectives(objective_id),
                    project_id TEXT NOT NULL REFERENCES projects(project_id),
                    revision INTEGER NOT NULL CHECK(revision > 0),
                    status TEXT NOT NULL CHECK(status IN ('DRAFT','PUBLISHED')),
                    created_at TEXT NOT NULL,
                    published_at TEXT,
                    ordered_task_ids_json TEXT NOT NULL,
                    waves_json TEXT NOT NULL,
                    dependency_count INTEGER NOT NULL CHECK(dependency_count >= 0),
                    UNIQUE(objective_id, revision)
                );
                CREATE INDEX IF NOT EXISTS idx_plan_revisions_objective
                    ON plan_revisions(objective_id, revision DESC);
                CREATE TABLE IF NOT EXISTS plan_tasks (
                    plan_id TEXT NOT NULL REFERENCES plan_revisions(plan_id),
                    task_id TEXT NOT NULL REFERENCES tasks(task_id),
                    priority INTEGER NOT NULL CHECK(priority BETWEEN 0 AND 100),
                    PRIMARY KEY(plan_id, task_id)
                );
                CREATE TABLE IF NOT EXISTS plan_dependencies (
                    plan_id TEXT NOT NULL,
                    task_id TEXT NOT NULL,
                    depends_on_task_id TEXT NOT NULL,
                    PRIMARY KEY(plan_id, task_id, depends_on_task_id),
                    FOREIGN KEY(plan_id, task_id)
                        REFERENCES plan_tasks(plan_id, task_id),
                    FOREIGN KEY(plan_id, depends_on_task_id)
                        REFERENCES plan_tasks(plan_id, task_id),
                    CHECK(task_id <> depends_on_task_id)
                );
                CREATE TRIGGER IF NOT EXISTS published_plan_revision_immutable
                BEFORE UPDATE ON plan_revisions
                WHEN OLD.status = 'PUBLISHED'
                BEGIN
                    SELECT RAISE(ABORT, 'published plan revision is immutable');
                END;
                CREATE TRIGGER IF NOT EXISTS published_plan_revision_no_delete
                BEFORE DELETE ON plan_revisions
                WHEN OLD.status = 'PUBLISHED'
                BEGIN
                    SELECT RAISE(ABORT, 'published plan revision cannot be deleted');
                END;
                CREATE TRIGGER IF NOT EXISTS published_plan_tasks_no_insert
                BEFORE INSERT ON plan_tasks
                WHEN (SELECT status FROM plan_revisions WHERE plan_id=NEW.plan_id) = 'PUBLISHED'
                BEGIN
                    SELECT RAISE(ABORT, 'published plan revision is immutable');
                END;
                CREATE TRIGGER IF NOT EXISTS published_plan_tasks_no_update
                BEFORE UPDATE ON plan_tasks
                WHEN (SELECT status FROM plan_revisions WHERE plan_id=OLD.plan_id) = 'PUBLISHED'
                BEGIN
                    SELECT RAISE(ABORT, 'published plan revision is immutable');
                END;
                CREATE TRIGGER IF NOT EXISTS published_plan_tasks_no_delete
                BEFORE DELETE ON plan_tasks
                WHEN (SELECT status FROM plan_revisions WHERE plan_id=OLD.plan_id) = 'PUBLISHED'
                BEGIN
                    SELECT RAISE(ABORT, 'published plan revision is immutable');
                END;
                CREATE TRIGGER IF NOT EXISTS published_plan_dependencies_no_insert
                BEFORE INSERT ON plan_dependencies
                WHEN (SELECT status FROM plan_revisions WHERE plan_id=NEW.plan_id) = 'PUBLISHED'
                BEGIN
                    SELECT RAISE(ABORT, 'published plan revision is immutable');
                END;
                CREATE TRIGGER IF NOT EXISTS published_plan_dependencies_no_update
                BEFORE UPDATE ON plan_dependencies
                WHEN (SELECT status FROM plan_revisions WHERE plan_id=OLD.plan_id) = 'PUBLISHED'
                BEGIN
                    SELECT RAISE(ABORT, 'published plan revision is immutable');
                END;
                CREATE TRIGGER IF NOT EXISTS published_plan_dependencies_no_delete
                BEFORE DELETE ON plan_dependencies
                WHEN (SELECT status FROM plan_revisions WHERE plan_id=OLD.plan_id) = 'PUBLISHED'
                BEGIN
                    SELECT RAISE(ABORT, 'published plan revision is immutable');
                END;
            """)
            conn.execute(
                "INSERT OR IGNORE INTO director_meta(key,value) VALUES('schema_version',?)",
                (str(self.DIRECTOR_SCHEMA_VERSION),),
            )
            version = int(conn.execute(
                "SELECT value FROM director_meta WHERE key='schema_version'"
            ).fetchone()["value"])
            if version != self.DIRECTOR_SCHEMA_VERSION:
                raise RuntimeError(
                    f"Unsupported Project Director schema {version}; "
                    f"expected {self.DIRECTOR_SCHEMA_VERSION}"
                )

    @staticmethod
    def _objective(row: sqlite3.Row) -> Objective:
        return Objective(row["objective_id"], row["project_id"], row["title"],
                         row["description"], row["status"], row["created_at"])

    @staticmethod
    def _plan(row: sqlite3.Row) -> PlanRevision:
        return PlanRevision(
            row["plan_id"], row["objective_id"], row["project_id"],
            row["revision"], row["status"], row["created_at"],
            row["published_at"], tuple(json.loads(row["ordered_task_ids_json"])),
            tuple(tuple(wave) for wave in json.loads(row["waves_json"])),
            row["dependency_count"],
        )

    @staticmethod
    def _canonical_json(value: dict) -> str:
        return json.dumps(value, ensure_ascii=False, sort_keys=True,
                          separators=(",", ":"), allow_nan=False)

    def create_baseline_revision(
        self, *, project_id: str, content: dict, created_by: str,
    ) -> ProjectBaseline:
        if not isinstance(project_id, str) or not project_id.strip():
            raise ValidationError("project_id is required")
        if not isinstance(created_by, str) or not created_by.strip():
            raise ValidationError("created_by must be a verified principal ID")
        if not isinstance(content, dict):
            raise ValidationError("baseline content must be a JSON object")
        if "lifecycle_stage_id" in content:
            require_lifecycle_stage_id(content["lifecycle_stage_id"], "lifecycle_stage_id")
        required = {
            "route", "stage_id", "goal", "requirements", "constraints",
            "assumptions", "unknowns", "risks", "dependencies", "scope",
            "agent_role_requirements", "accepted_memory_candidate_ids",
            "prompt_work_package_candidate_id", "prompt_work_package_source_id",
            "prompt_work_package_ref", "prompt_work_package_digest",
            "acceptance_criteria", "budget",
        }
        missing = sorted(key for key in required if key not in content)
        if missing:
            raise ValidationError("baseline missing required fields: " + ", ".join(missing))
        if content.get("route") not in {"A", "B"}:
            raise ValidationError("baseline route must be A or B")
        if not isinstance(content.get("goal"), str) or not content["goal"].strip():
            raise ValidationError("baseline goal must be a non-empty string")
        if not isinstance(content.get("scope"), dict):
            raise ValidationError("baseline scope must be an object")
        for field in ("requirements", "constraints", "assumptions", "unknowns",
                      "risks", "dependencies", "agent_role_requirements",
                      "accepted_memory_candidate_ids", "acceptance_criteria"):
            value = content.get(field)
            if not isinstance(value, list) or any(
                not isinstance(item, str) or not item.strip() for item in value
            ):
                raise ValidationError(f"baseline {field} must be an array of non-empty strings")
        if len(content["accepted_memory_candidate_ids"]) > 12:
            raise ValidationError("baseline may select at most 12 accepted memory candidates")
        for field in ("requirements", "constraints", "scope",
                      "agent_role_requirements", "acceptance_criteria", "budget"):
            if not isinstance(content.get(field), (dict, list)):
                raise ValidationError(f"baseline {field} must be an object or array")
        for field in ("stage_id", "goal", "prompt_work_package_candidate_id",
                      "prompt_work_package_source_id", "prompt_work_package_ref",
                      "prompt_work_package_digest"):
            if not isinstance(content.get(field), str) or not content[field].strip():
                raise ValidationError(f"baseline {field} is required")
        try:
            canonical = self._canonical_json(content)
        except (TypeError, ValueError):
            raise ValidationError("baseline content must contain finite JSON values only") from None
        digest = "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        baseline_id = new_id("bas")
        now = utc_now()
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            if conn.execute("SELECT 1 FROM projects WHERE project_id=?",
                            (project_id,)).fetchone() is None:
                raise NotFoundError(f"Project not found: {project_id}")
            revision = int(conn.execute(
                "SELECT COALESCE(MAX(revision),0)+1 FROM project_baseline_revisions WHERE project_id=?",
                (project_id,),
            ).fetchone()[0])
            conn.execute(
                """INSERT INTO project_baseline_revisions
                   (baseline_id,project_id,revision,content_json,content_digest,created_by,created_at)
                   VALUES(?,?,?,?,?,?,?)""",
                (baseline_id, project_id, revision, canonical, digest, created_by.strip(), now),
            )
            self._event(conn, "project_baseline", baseline_id,
                        "project_baseline.created",
                        {"project_id": project_id, "revision": revision, "content_digest": digest})
            conn.commit()
        return ProjectBaseline(baseline_id, project_id, revision, json.loads(canonical),
                               digest, created_by.strip(), now)

    def approve_baseline_revision(
        self, *, project_id: str, baseline_id: str, approved_by: str,
    ) -> ApprovedProjectBaseline:
        if not isinstance(approved_by, str) or not approved_by.strip():
            raise ValidationError("approved_by must be a verified principal ID")
        now = utc_now()
        approval_ref = new_id("bap")
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                """SELECT * FROM project_baseline_revisions
                   WHERE project_id=? AND baseline_id=?""",
                (project_id, baseline_id),
            ).fetchone()
            if row is None:
                raise NotFoundError("Project baseline revision not found")
            existing = conn.execute(
                """SELECT 1 FROM project_baseline_approvals
                   WHERE project_id=? AND baseline_id=?""",
                (project_id, baseline_id),
            ).fetchone()
            if existing is not None:
                raise ConflictError("Project baseline revision is already approved")
            conn.execute(
                """INSERT INTO project_baseline_approvals
                   (approval_ref,project_id,baseline_id,approved_by,approved_at)
                   VALUES(?,?,?,?,?)""",
                (approval_ref, project_id, baseline_id, approved_by.strip(), now),
            )
            self._event(conn, "project_baseline", baseline_id,
                        "project_baseline.approved",
                        {"project_id": project_id, "approval_ref": approval_ref,
                         "approved_by": approved_by.strip()})
            conn.commit()
        return ApprovedProjectBaseline(
            baseline_id, project_id, row["revision"], json.loads(row["content_json"]),
            row["content_digest"], row["created_by"], row["created_at"],
            approved_by.strip(), now, approval_ref,
        )

    def get_baseline_revision(self, *, project_id: str, baseline_id: str) -> ProjectBaseline:
        with closing(self._connect()) as conn:
            row = conn.execute(
                """SELECT * FROM project_baseline_revisions
                   WHERE project_id=? AND baseline_id=?""",
                (project_id, baseline_id),
            ).fetchone()
        if row is None:
            raise NotFoundError("Project baseline revision not found")
        return ProjectBaseline(
            row["baseline_id"], row["project_id"], row["revision"],
            json.loads(row["content_json"]), row["content_digest"],
            row["created_by"], row["created_at"],
        )

    def get_baseline_project_id(self, baseline_id: str) -> str:
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT project_id FROM project_baseline_revisions WHERE baseline_id=?",
                (baseline_id,),
            ).fetchone()
        if row is None:
            raise NotFoundError("Project baseline revision not found")
        return row["project_id"]

    def get_approved_baseline(
        self, *, project_id: str, baseline_id: str,
    ) -> ApprovedProjectBaseline:
        with closing(self._connect()) as conn:
            row = conn.execute(
                """SELECT b.*,a.approved_by,a.approved_at,a.approval_ref
                   FROM project_baseline_revisions AS b
                   JOIN project_baseline_approvals AS a
                     ON a.project_id=b.project_id AND a.baseline_id=b.baseline_id
                   WHERE b.project_id=? AND b.baseline_id=?""",
                (project_id, baseline_id),
            ).fetchone()
        if row is None:
            raise NotFoundError("Approved project baseline revision not found")
        canonical = self._canonical_json(json.loads(row["content_json"]))
        digest = "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        if digest != row["content_digest"]:
            raise RuntimeError("Persisted project baseline digest mismatch")
        return ApprovedProjectBaseline(
            row["baseline_id"], row["project_id"], row["revision"],
            json.loads(canonical), row["content_digest"], row["created_by"],
            row["created_at"], row["approved_by"], row["approved_at"],
            row["approval_ref"],
        )

    def create_objective(self, project_id: str, title: str,
                         description: str = "") -> Objective:
        if not title or not title.strip():
            raise ValidationError("Objective title cannot be empty")
        objective = Objective(new_id("obj"), project_id, title.strip(),
                              description, "ACTIVE", utc_now())
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            if conn.execute("SELECT 1 FROM projects WHERE project_id=?",
                            (project_id,)).fetchone() is None:
                raise NotFoundError(f"Project not found: {project_id}")
            conn.execute(
                "INSERT INTO objectives VALUES(?,?,?,?,?,?)",
                (objective.objective_id, objective.project_id, objective.title,
                 objective.description, objective.status, objective.created_at),
            )
            self._event(conn, "objective", objective.objective_id,
                        "objective.created", {"project_id": project_id})
            conn.commit()
        return objective

    def get_objective(self, objective_id: str) -> Objective:
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT * FROM objectives WHERE objective_id=?",
                               (objective_id,)).fetchone()
        if row is None:
            raise NotFoundError(f"Objective not found: {objective_id}")
        return self._objective(row)

    def list_objectives(self, project_id: str, *, limit: int = 100,
                        offset: int = 0) -> list[Objective]:
        self._validate_page(limit, offset)
        with closing(self._connect()) as conn:
            rows = conn.execute(
                """SELECT * FROM objectives WHERE project_id=?
                   ORDER BY created_at, objective_id LIMIT ? OFFSET ?""",
                (project_id, limit, offset),
            ).fetchall()
        return [self._objective(row) for row in rows]

    def create_plan_revision(self, objective_id: str,
                             tasks: Iterable[PlannedTask]) -> PlanRevision:
        task_list = tuple(tasks)
        if not task_list:
            raise ValidationError("A plan revision must contain at least one task")
        plan = DependencyPlanner.build(task_list)
        task_ids = tuple(item.task_id for item in task_list)
        plan_id = new_id("pln")
        created_at = utc_now()
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            objective = conn.execute(
                "SELECT project_id FROM objectives WHERE objective_id=?",
                (objective_id,),
            ).fetchone()
            if objective is None:
                raise NotFoundError(f"Objective not found: {objective_id}")
            project_id = objective["project_id"]
            placeholders = ",".join("?" for _ in task_ids)
            rows = conn.execute(
                f"SELECT task_id,project_id FROM tasks WHERE task_id IN ({placeholders})",
                task_ids,
            ).fetchall()
            found = {row["task_id"]: row["project_id"] for row in rows}
            missing = sorted(set(task_ids) - found.keys())
            if missing:
                raise NotFoundError("Plan references unknown SCC tasks: " + ", ".join(missing))
            foreign = sorted(task_id for task_id, owner in found.items()
                             if owner != project_id)
            if foreign:
                raise ValidationError(
                    "Plan tasks must belong to the objective project: " + ", ".join(foreign)
                )
            revision = conn.execute(
                "SELECT COALESCE(MAX(revision),0)+1 AS next_revision "
                "FROM plan_revisions WHERE objective_id=?",
                (objective_id,),
            ).fetchone()["next_revision"]
            conn.execute(
                """INSERT INTO plan_revisions(
                    plan_id,objective_id,project_id,revision,status,created_at,
                    published_at,ordered_task_ids_json,waves_json,dependency_count
                ) VALUES(?,?,?,?,?,?,?,?,?,?)""",
                (plan_id, objective_id, project_id, revision, "DRAFT", created_at,
                 None, json.dumps(plan.ordered_task_ids),
                 json.dumps(plan.waves), plan.dependency_count),
            )
            for item in task_list:
                conn.execute(
                    "INSERT INTO plan_tasks(plan_id,task_id,priority) VALUES(?,?,?)",
                    (plan_id, item.task_id, item.priority),
                )
            for item in task_list:
                for dependency in item.depends_on:
                    conn.execute(
                        """INSERT INTO plan_dependencies(
                            plan_id,task_id,depends_on_task_id
                        ) VALUES(?,?,?)""",
                        (plan_id, item.task_id, dependency),
                    )
            self._event(conn, "plan_revision", plan_id, "plan_revision.created",
                        {"objective_id": objective_id, "revision": revision,
                         "task_count": len(task_list)})
            row = conn.execute("SELECT * FROM plan_revisions WHERE plan_id=?",
                               (plan_id,)).fetchone()
            conn.commit()
        return self._plan(row)

    def publish_plan_revision(self, plan_id: str) -> PlanRevision:
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM plan_revisions WHERE plan_id=?",
                               (plan_id,)).fetchone()
            if row is None:
                raise NotFoundError(f"Plan revision not found: {plan_id}")
            if row["status"] == "PUBLISHED":
                conn.commit()
                return self._plan(row)
            published_at = utc_now()
            conn.execute(
                "UPDATE plan_revisions SET status='PUBLISHED',published_at=? WHERE plan_id=?",
                (published_at, plan_id),
            )
            self._event(conn, "plan_revision", plan_id, "plan_revision.published",
                        {"revision": row["revision"]})
            updated = conn.execute("SELECT * FROM plan_revisions WHERE plan_id=?",
                                    (plan_id,)).fetchone()
            conn.commit()
        return self._plan(updated)

    def get_plan_revision(self, plan_id: str) -> PlanRevision:
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT * FROM plan_revisions WHERE plan_id=?",
                               (plan_id,)).fetchone()
        if row is None:
            raise NotFoundError(f"Plan revision not found: {plan_id}")
        return self._plan(row)

    def list_plan_revisions(self, objective_id: str, *, limit: int = 100,
                            offset: int = 0) -> list[PlanRevision]:
        self._validate_page(limit, offset)
        with closing(self._connect()) as conn:
            if conn.execute(
                "SELECT 1 FROM objectives WHERE objective_id=?", (objective_id,)
            ).fetchone() is None:
                raise NotFoundError(f"Objective not found: {objective_id}")
            rows = conn.execute(
                """SELECT * FROM plan_revisions WHERE objective_id=?
                   ORDER BY revision DESC LIMIT ? OFFSET ?""",
                (objective_id, limit, offset),
            ).fetchall()
        return [self._plan(row) for row in rows]

    def get_plan_tasks(self, plan_id: str) -> tuple[PlannedTask, ...]:
        with closing(self._connect()) as conn:
            plan = conn.execute(
                "SELECT ordered_task_ids_json FROM plan_revisions WHERE plan_id=?",
                (plan_id,),
            ).fetchone()
            if plan is None:
                raise NotFoundError(f"Plan revision not found: {plan_id}")
            rows = conn.execute(
                """SELECT pt.task_id,pt.priority,pd.depends_on_task_id
                   FROM plan_tasks pt LEFT JOIN plan_dependencies pd
                   ON pd.plan_id=pt.plan_id AND pd.task_id=pt.task_id
                   WHERE pt.plan_id=? ORDER BY pt.task_id,pd.depends_on_task_id""",
                (plan_id,),
            ).fetchall()
        dependencies: dict[str, list[str]] = {}
        priorities: dict[str, int] = {}
        for row in rows:
            priorities[row["task_id"]] = row["priority"]
            dependencies.setdefault(row["task_id"], [])
            if row["depends_on_task_id"] is not None:
                dependencies[row["task_id"]].append(row["depends_on_task_id"])
        ordered_ids = json.loads(plan["ordered_task_ids_json"])
        if set(ordered_ids) != set(priorities) or len(ordered_ids) != len(priorities):
            raise RuntimeError("Persisted plan task order does not match task records")
        return tuple(
            PlannedTask(task_id, tuple(dependencies[task_id]), priorities[task_id])
            for task_id in ordered_ids
        )

    @staticmethod
    def _validate_page(limit: int, offset: int) -> None:
        if not 1 <= limit <= 500:
            raise ValidationError("limit must be between 1 and 500")
        if offset < 0:
            raise ValidationError("offset cannot be negative")

    @staticmethod
    def _event(conn: sqlite3.Connection, aggregate_type: str,
               aggregate_id: str, event_type: str, payload: dict) -> None:
        conn.execute(
            """INSERT INTO audit_events(
                event_id,aggregate_type,aggregate_id,event_type,occurred_at,payload_json
            ) VALUES(?,?,?,?,?,?)""",
            (new_id("evt"), aggregate_type, aggregate_id, event_type, utc_now(),
             json.dumps(payload, sort_keys=True, ensure_ascii=False)),
        )
