"""Immutable source registry for SCC project memory.

The registry stores provenance metadata and content digests, never source bytes.
Knowledge extraction remains an explicit caller decision.
"""
from __future__ import annotations

import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from .errors import NotFoundError, ValidationError
from .models import new_id, utc_now

_ALLOWED_SOURCE_TYPES = frozenset({
    "DOCUMENT", "CONVERSATION", "TASK", "OPERATION", "MANUAL"
})
_MAX_REF = 2048
_MAX_TITLE = 512
_MAX_MEDIA_TYPE = 128


@dataclass(frozen=True, slots=True)
class ProjectMemorySource:
    source_id: str
    project_id: str
    source_type: str
    source_ref: str
    title: str
    media_type: str | None
    content_digest: str
    registered_at: str


class ProjectMemorySourceStore:
    """Append-only, project-scoped registry of source artifacts."""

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
                CREATE TABLE IF NOT EXISTS project_memory_sources (
                    source_id TEXT PRIMARY KEY,
                    project_id TEXT NOT NULL REFERENCES projects(project_id),
                    source_type TEXT NOT NULL CHECK(source_type IN
                        ('DOCUMENT','CONVERSATION','TASK','OPERATION','MANUAL')),
                    source_ref TEXT NOT NULL,
                    title TEXT NOT NULL,
                    media_type TEXT,
                    content_digest TEXT NOT NULL,
                    registered_at TEXT NOT NULL,
                    UNIQUE(project_id, source_type, source_ref, content_digest),
                    UNIQUE(project_id, source_id)
                );
                CREATE INDEX IF NOT EXISTS idx_project_memory_sources_scope
                    ON project_memory_sources(project_id, registered_at DESC);
                CREATE TRIGGER IF NOT EXISTS project_memory_sources_no_update
                BEFORE UPDATE ON project_memory_sources BEGIN
                    SELECT RAISE(ABORT, 'Project memory sources are append-only');
                END;
                CREATE TRIGGER IF NOT EXISTS project_memory_sources_no_delete
                BEFORE DELETE ON project_memory_sources BEGIN
                    SELECT RAISE(ABORT, 'Project memory sources are append-only');
                END;
            """)

    @staticmethod
    def _source(row: sqlite3.Row) -> ProjectMemorySource:
        return ProjectMemorySource(
            source_id=row["source_id"], project_id=row["project_id"],
            source_type=row["source_type"], source_ref=row["source_ref"],
            title=row["title"], media_type=row["media_type"],
            content_digest=row["content_digest"],
            registered_at=row["registered_at"],
        )

    def register_source(
        self, *, project_id: str, source_type: str, source_ref: str,
        title: str, content_digest: str, media_type: str | None = None,
    ) -> ProjectMemorySource:
        if not isinstance(project_id, str) or not project_id.strip():
            raise ValidationError("project_id must be a non-empty string")
        if not isinstance(source_type, str) or source_type not in _ALLOWED_SOURCE_TYPES:
            raise ValidationError("unsupported project memory source_type")
        if not isinstance(source_ref, str) or not source_ref.strip() or len(source_ref) > _MAX_REF:
            raise ValidationError("source_ref must contain 1..2048 characters")
        if not isinstance(title, str) or not title.strip() or len(title) > _MAX_TITLE:
            raise ValidationError("title must contain 1..512 characters")
        if not isinstance(content_digest, str) or len(content_digest) != 64 or any(
            char not in "0123456789abcdef" for char in content_digest
        ):
            raise ValidationError("content_digest must be a lowercase SHA-256 hex digest")
        if media_type is not None and (
            not isinstance(media_type, str) or not media_type.strip()
            or len(media_type) > _MAX_MEDIA_TYPE
        ):
            raise ValidationError("media_type must contain 1..128 characters or be None")

        project = project_id.strip()
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            if conn.execute(
                "SELECT 1 FROM projects WHERE project_id=?", (project,)
            ).fetchone() is None:
                raise NotFoundError("SCC project not found")
            row = conn.execute(
                """SELECT * FROM project_memory_sources
                   WHERE project_id=? AND source_type=? AND source_ref=?
                     AND content_digest=?""",
                (project, source_type, source_ref.strip(), content_digest),
            ).fetchone()
            if row is not None:
                conn.commit()
                return self._source(row)
            source = ProjectMemorySource(
                source_id=new_id("src"), project_id=project,
                source_type=source_type, source_ref=source_ref.strip(),
                title=title.strip(), media_type=media_type.strip() if media_type else None,
                content_digest=content_digest, registered_at=utc_now(),
            )
            conn.execute(
                """INSERT INTO project_memory_sources
                   (source_id,project_id,source_type,source_ref,title,media_type,
                    content_digest,registered_at)
                   VALUES(?,?,?,?,?,?,?,?)""",
                (source.source_id, source.project_id, source.source_type,
                 source.source_ref, source.title, source.media_type,
                 source.content_digest, source.registered_at),
            )
            conn.commit()
            return source

    def get_source(self, *, project_id: str, source_id: str) -> ProjectMemorySource:
        if not isinstance(project_id, str) or not project_id.strip():
            raise ValidationError("project_id must be a non-empty string")
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT * FROM project_memory_sources WHERE project_id=? AND source_id=?",
                (project_id, source_id),
            ).fetchone()
        if row is None:
            raise NotFoundError("Project memory source not found")
        return self._source(row)

    def list_sources(
        self, *, project_id: str, limit: int = 50, offset: int = 0,
    ) -> list[ProjectMemorySource]:
        if not isinstance(project_id, str) or not project_id.strip():
            raise ValidationError("project_id must be a non-empty string")
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 100:
            raise ValidationError("limit must be between 1 and 100")
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            raise ValidationError("offset must be a non-negative integer")
        with closing(self._connect()) as conn:
            rows = conn.execute(
                """SELECT * FROM project_memory_sources WHERE project_id=?
                   ORDER BY registered_at DESC, source_id LIMIT ? OFFSET ?""",
                (project_id, limit, offset),
            ).fetchall()
        return [self._source(row) for row in rows]
