"""Structured, project-scoped knowledge memory for SCC.

This first layer stores immutable knowledge records with explicit provenance.
It deliberately uses SQLite lexical retrieval; embeddings and model-generated
summaries are separate future capabilities.
"""
from __future__ import annotations

import hashlib
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from .errors import ConflictError, NotFoundError, ValidationError
from .models import new_id, utc_now

_ALLOWED_CATEGORIES = frozenset({"DECISION", "FACT", "CONSTRAINT", "NOTE"})
_ALLOWED_SOURCE_TYPES = frozenset({"DOCUMENT", "CONVERSATION", "TASK", "OPERATION", "MANUAL"})
_MAX_CONTENT = 20_000
_MAX_SOURCE_REF = 2_048
_MAX_RESULTS = 100


@dataclass(frozen=True, slots=True)
class ProjectMemoryItem:
    memory_id: str
    project_id: str
    category: str
    content: str
    source_type: str
    source_ref: str
    source_digest: str | None
    supersedes_memory_id: str | None
    created_at: str


class ProjectMemoryStore:
    """Append-only knowledge records scoped to an existing SCC project."""

    SCHEMA_VERSION = 1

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
                CREATE TABLE IF NOT EXISTS project_memory_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS project_memory_items (
                    memory_id TEXT PRIMARY KEY,
                    project_id TEXT NOT NULL REFERENCES projects(project_id),
                    category TEXT NOT NULL CHECK(category IN
                        ('DECISION','FACT','CONSTRAINT','NOTE')),
                    content TEXT NOT NULL,
                    source_type TEXT NOT NULL CHECK(source_type IN
                        ('DOCUMENT','CONVERSATION','TASK','OPERATION','MANUAL')),
                    source_ref TEXT NOT NULL,
                    source_digest TEXT,
                    supersedes_memory_id TEXT REFERENCES project_memory_items(memory_id),
                    created_at TEXT NOT NULL,
                    UNIQUE(project_id, memory_id)
                );
                CREATE INDEX IF NOT EXISTS idx_project_memory_scope
                    ON project_memory_items(project_id, created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_project_memory_supersedes
                    ON project_memory_items(supersedes_memory_id);
                CREATE TRIGGER IF NOT EXISTS project_memory_no_update
                BEFORE UPDATE ON project_memory_items BEGIN
                    SELECT RAISE(ABORT, 'Project memory records are append-only');
                END;
                CREATE TRIGGER IF NOT EXISTS project_memory_no_delete
                BEFORE DELETE ON project_memory_items BEGIN
                    SELECT RAISE(ABORT, 'Project memory records are append-only');
                END;
            """)
            conn.execute(
                "INSERT OR IGNORE INTO project_memory_meta(key,value) VALUES('schema_version',?)",
                (str(self.SCHEMA_VERSION),),
            )
            version = int(conn.execute(
                "SELECT value FROM project_memory_meta WHERE key='schema_version'"
            ).fetchone()["value"])
            if version != self.SCHEMA_VERSION:
                raise RuntimeError(
                    f"Unsupported project memory schema {version}; expected {self.SCHEMA_VERSION}"
                )

    @staticmethod
    def _item(row: sqlite3.Row) -> ProjectMemoryItem:
        return ProjectMemoryItem(
            memory_id=row["memory_id"], project_id=row["project_id"],
            category=row["category"], content=row["content"],
            source_type=row["source_type"], source_ref=row["source_ref"],
            source_digest=row["source_digest"],
            supersedes_memory_id=row["supersedes_memory_id"],
            created_at=row["created_at"],
        )

    def add_memory(
        self, *, project_id: str, category: str, content: str,
        source_type: str, source_ref: str, source_digest: str | None = None,
        supersedes_memory_id: str | None = None,
    ) -> ProjectMemoryItem:
        if not isinstance(project_id, str) or not project_id.strip():
            raise ValidationError("project_id must be a non-empty string")
        if not isinstance(category, str) or category not in _ALLOWED_CATEGORIES:
            raise ValidationError("unsupported project memory category")
        if not isinstance(content, str) or not content.strip() or len(content) > _MAX_CONTENT:
            raise ValidationError("content must contain 1..20000 characters")
        if not isinstance(source_type, str) or source_type not in _ALLOWED_SOURCE_TYPES:
            raise ValidationError("unsupported project memory source_type")
        if not isinstance(source_ref, str) or not source_ref.strip() or len(source_ref) > _MAX_SOURCE_REF:
            raise ValidationError("source_ref must contain 1..2048 characters")
        if source_digest is not None and (
            not isinstance(source_digest, str)
            or len(source_digest) != 64
            or any(ch not in "0123456789abcdef" for ch in source_digest)
        ):
            raise ValidationError("source_digest must be a lowercase SHA-256 hex digest")
        if supersedes_memory_id is not None and (
            not isinstance(supersedes_memory_id, str) or not supersedes_memory_id.strip()
        ):
            raise ValidationError("supersedes_memory_id must be a non-empty string or None")

        now = utc_now()
        item = ProjectMemoryItem(
            memory_id=new_id("mem"), project_id=project_id.strip(),
            category=category, content=content.strip(), source_type=source_type,
            source_ref=source_ref.strip(), source_digest=source_digest,
            supersedes_memory_id=supersedes_memory_id, created_at=now,
        )
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            if conn.execute(
                "SELECT 1 FROM projects WHERE project_id=?", (item.project_id,)
            ).fetchone() is None:
                raise NotFoundError("SCC project not found")
            if supersedes_memory_id is not None:
                previous = conn.execute(
                    "SELECT project_id FROM project_memory_items WHERE memory_id=?",
                    (supersedes_memory_id,),
                ).fetchone()
                if previous is None or previous["project_id"] != item.project_id:
                    raise ValidationError(
                        "superseded memory must exist in the same project"
                    )
                already_superseded = conn.execute(
                    "SELECT 1 FROM project_memory_items WHERE supersedes_memory_id=?",
                    (supersedes_memory_id,),
                ).fetchone()
                if already_superseded is not None:
                    raise ConflictError("memory record has already been superseded")
            conn.execute(
                """INSERT INTO project_memory_items
                   (memory_id,project_id,category,content,source_type,source_ref,
                    source_digest,supersedes_memory_id,created_at)
                   VALUES(?,?,?,?,?,?,?,?,?)""",
                (item.memory_id, item.project_id, item.category, item.content,
                 item.source_type, item.source_ref, item.source_digest,
                 item.supersedes_memory_id, item.created_at),
            )
            conn.commit()
        return item

    def get_memory(self, *, project_id: str, memory_id: str) -> ProjectMemoryItem:
        if not isinstance(project_id, str) or not project_id.strip():
            raise ValidationError("project_id must be a non-empty string")
        with closing(self._connect()) as conn:
            row = conn.execute(
                """SELECT * FROM project_memory_items
                   WHERE project_id=? AND memory_id=?""",
                (project_id, memory_id),
            ).fetchone()
        if row is None:
            raise NotFoundError("Project memory item not found")
        return self._item(row)

    def is_current_memory(self, *, project_id: str, memory_id: str) -> bool:
        """Return whether the memory item has not been superseded by a later item."""
        if not isinstance(project_id, str) or not project_id.strip():
            raise ValidationError("project_id must be a non-empty string")
        if not isinstance(memory_id, str) or not memory_id.strip():
            raise ValidationError("memory_id must be a non-empty string")
        with closing(self._connect()) as conn:
            row = conn.execute(
                """SELECT 1 FROM project_memory_items AS m
                   WHERE m.project_id=? AND m.memory_id=?
                     AND NOT EXISTS (
                       SELECT 1 FROM project_memory_items AS newer
                       WHERE newer.supersedes_memory_id=m.memory_id
                     )""",
                (project_id.strip(), memory_id.strip()),
            ).fetchone()
        return row is not None

    def search_memory(
        self, *, project_id: str, query: str | None = None,
        category: str | None = None, limit: int = 20, offset: int = 0,
    ) -> list[ProjectMemoryItem]:
        if not isinstance(project_id, str) or not project_id.strip():
            raise ValidationError("project_id must be a non-empty string")
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= _MAX_RESULTS:
            raise ValidationError("limit must be between 1 and 100")
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            raise ValidationError("offset must be a non-negative integer")
        if query is not None and (not isinstance(query, str) or len(query) > 500):
            raise ValidationError("query must be a string of at most 500 characters")
        if category is not None and category not in _ALLOWED_CATEGORIES:
            raise ValidationError("unsupported project memory category")

        clauses = ["m.project_id=?"]
        params: list[object] = [project_id]
        if query and query.strip():
            clauses.append("instr(lower(m.content), lower(?)) > 0")
            params.append(query.strip())
        if category is not None:
            clauses.append("m.category=?")
            params.append(category)
        where = " AND ".join(clauses)
        sql = f"""SELECT m.* FROM project_memory_items AS m
            WHERE {where}
              AND NOT EXISTS (
                  SELECT 1 FROM project_memory_items AS newer
                  WHERE newer.supersedes_memory_id=m.memory_id
              )
            ORDER BY m.created_at DESC, m.memory_id
            LIMIT ? OFFSET ?"""
        params.extend([limit, offset])
        with closing(self._connect()) as conn:
            rows = conn.execute(sql, params).fetchall()
        return [self._item(row) for row in rows]

    @staticmethod
    def digest_content(content: str) -> str:
        if not isinstance(content, str):
            raise ValidationError("content must be a string")
        return hashlib.sha256(content.encode("utf-8")).hexdigest()
