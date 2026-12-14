"""Append-only human review queue for document-backed contradiction pairs.

This workflow stages exact statement pairs and captures a human label. It does
not alter project memory, accept candidates, or execute the detector.
"""
from __future__ import annotations

import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from .errors import ConflictError, NotFoundError, ValidationError
from .models import new_id, utc_now
from .project_memory_contradiction_evaluation import (
    validate_human_reviewed_corpus,
)

_LABELS = frozenset({"CONFLICT", "NO_CONFLICT", "ABSTAIN"})
_CATEGORIES = frozenset({"DECISION", "FACT", "CONSTRAINT", "NOTE"})
_MAX_STATEMENT = 20_000
_MAX_REF = 2_048
_MAX_RATIONALE = 4_000
_MAX_PAGE = 100


@dataclass(frozen=True, slots=True)
class ContradictionReviewCase:
    case_id: str
    project_id: str
    left_content: str
    right_content: str
    left_category: str
    right_category: str
    left_source_ref: str
    right_source_ref: str
    created_at: str
    status: str
    expected: str | None
    reviewer: str | None
    reviewed_at: str | None
    annotation_rationale: str | None


class ProjectMemoryContradictionReviewQueue:
    """Project-scoped, append-only queue with one-way human review."""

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
            required = {"projects"}
            present = {
                row["name"] for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            missing = sorted(required - present)
            if missing:
                raise RuntimeError(
                    "Initialize SCC core before contradiction review queue; "
                    f"missing tables: {', '.join(missing)}"
                )
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS project_contradiction_review_cases (
                    case_id TEXT PRIMARY KEY,
                    project_id TEXT NOT NULL REFERENCES projects(project_id),
                    left_content TEXT NOT NULL,
                    right_content TEXT NOT NULL,
                    left_category TEXT NOT NULL CHECK(left_category IN
                        ('DECISION','FACT','CONSTRAINT','NOTE')),
                    right_category TEXT NOT NULL CHECK(right_category IN
                        ('DECISION','FACT','CONSTRAINT','NOTE')),
                    left_source_ref TEXT NOT NULL,
                    right_source_ref TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    identity_key TEXT,
                    UNIQUE(project_id, case_id)
                );
                CREATE INDEX IF NOT EXISTS idx_contradiction_review_scope
                    ON project_contradiction_review_cases(project_id, created_at DESC);
                CREATE TRIGGER IF NOT EXISTS contradiction_review_cases_no_update
                BEFORE UPDATE ON project_contradiction_review_cases BEGIN
                    SELECT RAISE(ABORT, 'Contradiction review cases are append-only');
                END;
                CREATE TRIGGER IF NOT EXISTS contradiction_review_cases_no_delete
                BEFORE DELETE ON project_contradiction_review_cases BEGIN
                    SELECT RAISE(ABORT, 'Contradiction review cases are append-only');
                END;
                CREATE TABLE IF NOT EXISTS project_contradiction_review_events (
                    event_seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    project_id TEXT NOT NULL,
                    case_id TEXT NOT NULL,
                    event_type TEXT NOT NULL CHECK(event_type IN
                        ('PENDING_REVIEW','REVIEWED')),
                    occurred_at TEXT NOT NULL,
                    expected_label TEXT CHECK(expected_label IN
                        ('CONFLICT','NO_CONFLICT','ABSTAIN')),
                    reviewer TEXT,
                    annotation_rationale TEXT,
                    FOREIGN KEY(project_id, case_id)
                        REFERENCES project_contradiction_review_cases(project_id, case_id)
                );
                CREATE INDEX IF NOT EXISTS idx_contradiction_review_events
                    ON project_contradiction_review_events(project_id, case_id, event_seq);
                CREATE TRIGGER IF NOT EXISTS contradiction_review_events_no_update
                BEFORE UPDATE ON project_contradiction_review_events BEGIN
                    SELECT RAISE(ABORT, 'Contradiction review events are append-only');
                END;
                CREATE TRIGGER IF NOT EXISTS contradiction_review_events_no_delete
                BEFORE DELETE ON project_contradiction_review_events BEGIN
                    SELECT RAISE(ABORT, 'Contradiction review events are append-only');
                END;
            """)
            columns = {
                row["name"] for row in conn.execute(
                    "PRAGMA table_info(project_contradiction_review_cases)"
                ).fetchall()
            }
            if "identity_key" not in columns:
                conn.execute(
                    "ALTER TABLE project_contradiction_review_cases ADD COLUMN identity_key TEXT"
                )
            conn.execute(
                """CREATE UNIQUE INDEX IF NOT EXISTS
                   idx_contradiction_review_identity
                   ON project_contradiction_review_cases(project_id, identity_key)
                   WHERE identity_key IS NOT NULL"""
            )

    @staticmethod
    def _case(row: sqlite3.Row) -> ContradictionReviewCase:
        return ContradictionReviewCase(
            case_id=row["case_id"], project_id=row["project_id"],
            left_content=row["left_content"], right_content=row["right_content"],
            left_category=row["left_category"], right_category=row["right_category"],
            left_source_ref=row["left_source_ref"], right_source_ref=row["right_source_ref"],
            created_at=row["created_at"], status=row["status"],
            expected=row["expected_label"], reviewer=row["reviewer"],
            reviewed_at=row["reviewed_at"],
            annotation_rationale=row["annotation_rationale"],
        )

    @staticmethod
    def _select_sql() -> str:
        return """SELECT c.*, e.event_type AS status,
                         e.expected_label, e.reviewer,
                         CASE WHEN e.event_type='REVIEWED' THEN e.occurred_at END AS reviewed_at,
                         e.annotation_rationale
                  FROM project_contradiction_review_cases AS c
                  JOIN project_contradiction_review_events AS e
                    ON e.event_seq=(
                        SELECT MAX(last.event_seq)
                        FROM project_contradiction_review_events AS last
                        WHERE last.project_id=c.project_id AND last.case_id=c.case_id
                    )"""

    def create_case(
        self, *, project_id: str, left_content: str, right_content: str,
        left_category: str, right_category: str,
        left_source_ref: str, right_source_ref: str,
    ) -> ContradictionReviewCase:
        if not isinstance(project_id, str) or not project_id.strip():
            raise ValidationError("project_id must be a non-empty string")
        for name, value in (("left_content", left_content), ("right_content", right_content)):
            if not isinstance(value, str) or not value.strip() or len(value) > _MAX_STATEMENT:
                raise ValidationError(f"{name} must contain 1..20000 characters")
        for name, value in (("left_category", left_category), ("right_category", right_category)):
            if not isinstance(value, str) or value not in _CATEGORIES:
                raise ValidationError(f"unsupported {name}")
        for name, value in (("left_source_ref", left_source_ref), ("right_source_ref", right_source_ref)):
            if not isinstance(value, str) or not value.strip() or len(value) > _MAX_REF:
                raise ValidationError(f"{name} must contain 1..2048 characters")

        project = project_id.strip()
        case_id = new_id("crv")
        created = utc_now()
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            if conn.execute("SELECT 1 FROM projects WHERE project_id=?", (project,)).fetchone() is None:
                raise NotFoundError("SCC project not found")
            conn.execute(
                """INSERT INTO project_contradiction_review_cases
                   (case_id,project_id,left_content,right_content,left_category,
                    right_category,left_source_ref,right_source_ref,created_at)
                   VALUES(?,?,?,?,?,?,?,?,?)""",
                (case_id, project, left_content, right_content, left_category,
                 right_category, left_source_ref.strip(), right_source_ref.strip(), created),
            )
            conn.execute(
                """INSERT INTO project_contradiction_review_events
                   (project_id,case_id,event_type,occurred_at)
                   VALUES(?,?,'PENDING_REVIEW',?)""",
                (project, case_id, created),
            )
            conn.commit()
        return self.get_case(project_id=project, case_id=case_id)

    def create_case_if_absent(
        self, *, project_id: str, left_content: str, right_content: str,
        left_category: str, right_category: str,
        left_source_ref: str, right_source_ref: str,
        identity_key: str,
    ) -> tuple[ContradictionReviewCase, bool]:
        """Atomically create a case once per project and SHA-256 identity."""
        if not isinstance(identity_key, str) or len(identity_key) != 64 or any(
            char not in "0123456789abcdef" for char in identity_key
        ):
            raise ValidationError("identity_key must be a lowercase SHA-256 hex digest")
        if not isinstance(project_id, str) or not project_id.strip():
            raise ValidationError("project_id must be a non-empty string")
        project = project_id.strip()
        # Validate all content and provenance through the canonical public method's
        # validation contract before entering the write transaction.
        for name, value in (("left_content", left_content), ("right_content", right_content)):
            if not isinstance(value, str) or not value.strip() or len(value) > _MAX_STATEMENT:
                raise ValidationError(f"{name} must contain 1..20000 characters")
        for name, value in (("left_category", left_category), ("right_category", right_category)):
            if not isinstance(value, str) or value not in _CATEGORIES:
                raise ValidationError(f"unsupported {name}")
        for name, value in (("left_source_ref", left_source_ref), ("right_source_ref", right_source_ref)):
            if not isinstance(value, str) or not value.strip() or len(value) > _MAX_REF:
                raise ValidationError(f"{name} must contain 1..2048 characters")

        created = utc_now()
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            if conn.execute(
                "SELECT 1 FROM projects WHERE project_id=?", (project,)
            ).fetchone() is None:
                raise NotFoundError("SCC project not found")
            existing = conn.execute(
                self._select_sql() + " WHERE c.project_id=? AND c.identity_key=?",
                (project, identity_key),
            ).fetchone()
            if existing is not None:
                conn.commit()
                return self._case(existing), False

            case_id = new_id("crv")
            conn.execute(
                """INSERT INTO project_contradiction_review_cases
                   (case_id,project_id,left_content,right_content,left_category,
                    right_category,left_source_ref,right_source_ref,created_at,identity_key)
                   VALUES(?,?,?,?,?,?,?,?,?,?)""",
                (case_id, project, left_content, right_content, left_category,
                 right_category, left_source_ref.strip(), right_source_ref.strip(),
                 created, identity_key),
            )
            conn.execute(
                """INSERT INTO project_contradiction_review_events
                   (project_id,case_id,event_type,occurred_at)
                   VALUES(?,?,'PENDING_REVIEW',?)""",
                (project, case_id, created),
            )
            row = conn.execute(
                self._select_sql() + " WHERE c.project_id=? AND c.case_id=?",
                (project, case_id),
            ).fetchone()
            conn.commit()
        return self._case(row), True

    def get_case(self, *, project_id: str, case_id: str) -> ContradictionReviewCase:
        if not isinstance(project_id, str) or not project_id.strip():
            raise ValidationError("project_id must be a non-empty string")
        with closing(self._connect()) as conn:
            row = conn.execute(
                self._select_sql() + " WHERE c.project_id=? AND c.case_id=?",
                (project_id.strip(), case_id),
            ).fetchone()
        if row is None:
            raise NotFoundError("Contradiction review case not found")
        return self._case(row)

    def list_cases(
        self, *, project_id: str, status: str | None = None,
        limit: int = 50, offset: int = 0,
    ) -> list[ContradictionReviewCase]:
        if not isinstance(project_id, str) or not project_id.strip():
            raise ValidationError("project_id must be a non-empty string")
        if status is not None and (not isinstance(status, str) or status not in {"PENDING_REVIEW", "REVIEWED"}):
            raise ValidationError("unsupported contradiction review status")
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= _MAX_PAGE:
            raise ValidationError("limit must be between 1 and 100")
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            raise ValidationError("offset must be a non-negative integer")
        sql = self._select_sql() + " WHERE c.project_id=?"
        params: list[Any] = [project_id.strip()]
        if status is not None:
            sql += " AND e.event_type=?"
            params.append(status)
        sql += " ORDER BY c.created_at, c.case_id LIMIT ? OFFSET ?"
        params.extend((limit, offset))
        with closing(self._connect()) as conn:
            rows = conn.execute(sql, params).fetchall()
        return [self._case(row) for row in rows]

    def count_cases(
        self, *, project_id: str, status: str | None = None,
    ) -> int:
        """Return the number of cases in one project and optional review state."""
        if not isinstance(project_id, str) or not project_id.strip():
            raise ValidationError("project_id must be a non-empty string")
        if status is not None and (
            not isinstance(status, str)
            or status not in {"PENDING_REVIEW", "REVIEWED"}
        ):
            raise ValidationError("unsupported contradiction review status")
        sql = """SELECT COUNT(*) AS total
                 FROM project_contradiction_review_cases AS c
                 JOIN project_contradiction_review_events AS e
                   ON e.event_seq=(
                       SELECT MAX(last.event_seq)
                       FROM project_contradiction_review_events AS last
                       WHERE last.project_id=c.project_id AND last.case_id=c.case_id
                   )
                 WHERE c.project_id=?"""
        params: list[Any] = [project_id.strip()]
        if status is not None:
            sql += " AND e.event_type=?"
            params.append(status)
        with closing(self._connect()) as conn:
            row = conn.execute(sql, params).fetchone()
        return int(row["total"])

    def review_case(
        self, *, project_id: str, case_id: str, expected: str,
        reviewer: str, annotation_rationale: str, reviewed_at: str | None = None,
    ) -> ContradictionReviewCase:
        if not isinstance(expected, str) or expected not in _LABELS:
            raise ValidationError("expected must be CONFLICT, NO_CONFLICT, or ABSTAIN")
        if not isinstance(reviewer, str) or not reviewer.strip() or len(reviewer) > 256:
            raise ValidationError("reviewer must contain 1..256 characters")
        if not isinstance(annotation_rationale, str) or not annotation_rationale.strip() or len(annotation_rationale) > _MAX_RATIONALE:
            raise ValidationError("annotation_rationale must contain 1..4000 characters")
        timestamp = utc_now() if reviewed_at is None else reviewed_at
        if not isinstance(timestamp, str) or not timestamp.strip():
            raise ValidationError("reviewed_at must be an ISO 8601 timestamp")
        try:
            parsed = datetime.fromisoformat(timestamp[:-1] + "+00:00" if timestamp.endswith("Z") else timestamp)
            if parsed.tzinfo is None or parsed.utcoffset() is None:
                raise ValueError("timezone offset required")
        except ValueError as exc:
            raise ValidationError("reviewed_at must be ISO 8601 with timezone offset") from exc

        project = project_id.strip() if isinstance(project_id, str) else ""
        if not project:
            raise ValidationError("project_id must be a non-empty string")
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            current = conn.execute(
                self._select_sql() + " WHERE c.project_id=? AND c.case_id=?",
                (project, case_id),
            ).fetchone()
            if current is None:
                raise NotFoundError("Contradiction review case not found")
            if current["status"] != "PENDING_REVIEW":
                raise ConflictError("contradiction review case is already reviewed")
            conn.execute(
                """INSERT INTO project_contradiction_review_events
                   (project_id,case_id,event_type,occurred_at,expected_label,reviewer,annotation_rationale)
                   VALUES(?,?,'REVIEWED',?,?,?,?)""",
                (project, case_id, timestamp, expected, reviewer.strip(), annotation_rationale.strip()),
            )
            conn.commit()
        return self.get_case(project_id=project, case_id=case_id)

    def export_reviewed_corpus(
        self, *, project_id: str, corpus_version: str,
    ) -> dict[str, object]:
        if not isinstance(corpus_version, str) or not corpus_version.strip():
            raise ValidationError("corpus_version must be a non-empty string")
        reviewed = self.list_cases(
            project_id=project_id, status="REVIEWED", limit=_MAX_PAGE,
        )
        if not reviewed:
            raise ValidationError("no reviewed cases available for corpus export")
        if len(self.list_cases(project_id=project_id, status="REVIEWED", limit=1, offset=_MAX_PAGE)) > 0:
            raise ValidationError("reviewed corpus export exceeds 100 cases; paginate before export")
        cases = [{
            "case_id": item.case_id,
            "left_content": item.left_content,
            "right_content": item.right_content,
            "left_category": item.left_category,
            "right_category": item.right_category,
            "expected": item.expected,
            "left_source_ref": item.left_source_ref,
            "right_source_ref": item.right_source_ref,
            "reviewer": item.reviewer,
            "reviewed_at": item.reviewed_at,
            "annotation_rationale": item.annotation_rationale,
        } for item in reviewed]
        payload: dict[str, object] = {
            "corpus_version": corpus_version.strip(),
            "project_id": project_id,
            "cases": cases,
        }
        validate_human_reviewed_corpus(payload)
        return payload
