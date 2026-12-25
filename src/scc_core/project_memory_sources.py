"""Immutable source registry and provenance links for SCC project memory.

The registry stores source metadata and content digests, never source bytes.
A source link is created only after a knowledge item has been explicitly
accepted into project memory. Links bind one memory item to one exact source
revision in the same project and are append-only.
"""
from __future__ import annotations

import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from .errors import ConflictError, NotFoundError, ValidationError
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


@dataclass(frozen=True, slots=True)
class ProjectMemorySourceLink:
    project_id: str
    memory_id: str
    source_id: str
    linked_at: str


class ProjectMemorySourceStore:
    """Append-only, project-scoped registry of source artifacts and links."""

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

                CREATE TABLE IF NOT EXISTS project_memory_source_links (
                    project_id TEXT NOT NULL,
                    memory_id TEXT NOT NULL,
                    source_id TEXT NOT NULL,
                    linked_at TEXT NOT NULL,
                    PRIMARY KEY(project_id, memory_id),
                    FOREIGN KEY(project_id, memory_id)
                        REFERENCES project_memory_items(project_id, memory_id),
                    FOREIGN KEY(project_id, source_id)
                        REFERENCES project_memory_sources(project_id, source_id)
                );
                CREATE INDEX IF NOT EXISTS idx_project_memory_source_links_source
                    ON project_memory_source_links(project_id, source_id);
                CREATE TRIGGER IF NOT EXISTS project_memory_source_links_no_update
                BEFORE UPDATE ON project_memory_source_links BEGIN
                    SELECT RAISE(ABORT, 'Project memory source links are append-only');
                END;
                CREATE TRIGGER IF NOT EXISTS project_memory_source_links_no_delete
                BEFORE DELETE ON project_memory_source_links BEGIN
                    SELECT RAISE(ABORT, 'Project memory source links are append-only');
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

    @staticmethod
    def _link(row: sqlite3.Row) -> ProjectMemorySourceLink:
        return ProjectMemorySourceLink(
            project_id=row["project_id"], memory_id=row["memory_id"],
            source_id=row["source_id"], linked_at=row["linked_at"],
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

    def link_memory(
        self, *, project_id: str, memory_id: str, source_id: str,
    ) -> ProjectMemorySourceLink:
        """Bind an accepted memory item to its exact registered source revision.

        The legacy provenance tuple on the memory item must match the source
        registry tuple exactly. A memory item can have only one primary source.
        """
        for name, value in (
            ("project_id", project_id), ("memory_id", memory_id),
            ("source_id", source_id),
        ):
            if not isinstance(value, str) or not value.strip():
                raise ValidationError(f"{name} must be a non-empty string")

        project = project_id.strip()
        memory = memory_id.strip()
        source = source_id.strip()
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                """SELECT m.project_id, m.source_type, m.source_ref, m.source_digest,
                          s.source_id, s.source_type AS registered_type,
                          s.source_ref AS registered_ref,
                          s.content_digest AS registered_digest
                   FROM project_memory_items AS m
                   JOIN project_memory_sources AS s
                     ON s.project_id=m.project_id
                   WHERE m.project_id=? AND m.memory_id=? AND s.source_id=?""",
                (project, memory, source),
            ).fetchone()
            if row is None:
                raise NotFoundError("Project memory item or source not found in project")
            existing = conn.execute(
                """SELECT * FROM project_memory_source_links
                   WHERE project_id=? AND memory_id=?""",
                (project, memory),
            ).fetchone()
            if existing is not None and existing["source_id"] != source:
                raise ConflictError("memory item already has a different primary source")

            if (
                row["source_type"] != row["registered_type"]
                or row["source_ref"] != row["registered_ref"]
                or row["source_digest"] != row["registered_digest"]
            ):
                raise ValidationError(
                    "memory provenance does not match the registered source revision"
                )

            if existing is not None:
                conn.commit()
                return self._link(existing)

            link = ProjectMemorySourceLink(
                project_id=project, memory_id=memory, source_id=source,
                linked_at=utc_now(),
            )
            conn.execute(
                """INSERT INTO project_memory_source_links
                   (project_id,memory_id,source_id,linked_at) VALUES(?,?,?,?)""",
                (link.project_id, link.memory_id, link.source_id, link.linked_at),
            )
            conn.commit()
            return link

    def get_source_for_memory(
        self, *, project_id: str, memory_id: str,
    ) -> ProjectMemorySource:
        if not isinstance(project_id, str) or not project_id.strip():
            raise ValidationError("project_id must be a non-empty string")
        if not isinstance(memory_id, str) or not memory_id.strip():
            raise ValidationError("memory_id must be a non-empty string")
        with closing(self._connect()) as conn:
            row = conn.execute(
                """SELECT s.* FROM project_memory_sources AS s
                   JOIN project_memory_source_links AS l
                     ON l.project_id=s.project_id AND l.source_id=s.source_id
                   WHERE l.project_id=? AND l.memory_id=?""",
                (project_id.strip(), memory_id.strip()),
            ).fetchone()
        if row is None:
            raise NotFoundError("No registered source linked to project memory item")
        return self._source(row)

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
