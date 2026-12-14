"""Human-reviewed proposals for structured project memory.

Candidates are immutable. Their lifecycle is represented by append-only events.
Acceptance atomically creates the memory item, links its exact source revision,
and records the acceptance event in one SQLite transaction.
"""
from __future__ import annotations

import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from .errors import ConflictError, NotFoundError, ValidationError
from .models import new_id, utc_now
from .project_memory import ProjectMemoryItem

_ALLOWED_CATEGORIES = frozenset({"DECISION", "FACT", "CONSTRAINT", "NOTE"})
_MAX_CONTENT = 20_000
_MAX_PAGE = 100


@dataclass(frozen=True, slots=True)
class ProjectMemoryCandidateEvidence:
    evidence_id: str
    project_id: str
    candidate_id: str
    rule_id: str
    extractor_version: str
    coordinate_space: str
    start_offset: int
    end_offset: int
    evidence_text: str
    created_at: str


@dataclass(frozen=True, slots=True)
class ProjectMemoryCandidateAcceptanceLineage:
    lineage_id: str
    project_id: str
    candidate_id: str
    memory_id: str
    source_id: str
    source_type: str
    source_ref: str
    source_digest: str
    acceptance_event_seq: int
    accepted_at: str


@dataclass(frozen=True, slots=True)
class ProjectMemoryCandidate:
    candidate_id: str
    project_id: str
    source_id: str
    category: str
    content: str
    created_at: str
    status: str
    reviewed_at: str | None
    memory_id: str | None
    review_note: str | None


class ProjectMemoryCandidateStore:
    """Append-only candidate proposals with explicit accept/reject decisions."""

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
            required = {"projects", "project_memory_items", "project_memory_sources"}
            present = {
                row["name"] for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            missing = sorted(required - present)
            if missing:
                raise RuntimeError(
                    "Initialize SCC core, project memory, and source registry first; "
                    f"missing tables: {', '.join(missing)}"
                )
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS project_memory_candidates (
                    candidate_id TEXT PRIMARY KEY,
                    project_id TEXT NOT NULL REFERENCES projects(project_id),
                    source_id TEXT NOT NULL,
                    category TEXT NOT NULL CHECK(category IN
                        ('DECISION','FACT','CONSTRAINT','NOTE')),
                    content TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    UNIQUE(project_id, candidate_id),
                    FOREIGN KEY(project_id, source_id)
                        REFERENCES project_memory_sources(project_id, source_id)
                );
                CREATE INDEX IF NOT EXISTS idx_project_memory_candidates_scope
                    ON project_memory_candidates(project_id, created_at DESC);
                CREATE TRIGGER IF NOT EXISTS project_memory_candidates_no_update
                BEFORE UPDATE ON project_memory_candidates BEGIN
                    SELECT RAISE(ABORT, 'Project memory candidates are append-only');
                END;
                CREATE TRIGGER IF NOT EXISTS project_memory_candidates_no_delete
                BEFORE DELETE ON project_memory_candidates BEGIN
                    SELECT RAISE(ABORT, 'Project memory candidates are append-only');
                END;

                CREATE TABLE IF NOT EXISTS project_memory_candidate_evidence (
                    evidence_id TEXT PRIMARY KEY,
                    project_id TEXT NOT NULL,
                    candidate_id TEXT NOT NULL,
                    rule_id TEXT NOT NULL,
                    extractor_version TEXT NOT NULL,
                    coordinate_space TEXT NOT NULL CHECK(
                        coordinate_space IN ('candidate_text_chars','document_text_chars')
                    ),
                    start_offset INTEGER NOT NULL CHECK(start_offset >= 0),
                    end_offset INTEGER NOT NULL CHECK(end_offset >= start_offset),
                    evidence_text TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(project_id, candidate_id)
                        REFERENCES project_memory_candidates(project_id, candidate_id)
                );
                CREATE INDEX IF NOT EXISTS idx_project_memory_candidate_evidence
                    ON project_memory_candidate_evidence(project_id, candidate_id);
                CREATE TRIGGER IF NOT EXISTS project_memory_candidate_evidence_no_update
                BEFORE UPDATE ON project_memory_candidate_evidence BEGIN
                    SELECT RAISE(ABORT, 'Candidate evidence is append-only');
                END;
                CREATE TRIGGER IF NOT EXISTS project_memory_candidate_evidence_no_delete
                BEFORE DELETE ON project_memory_candidate_evidence BEGIN
                    SELECT RAISE(ABORT, 'Candidate evidence is append-only');
                END;

                CREATE TABLE IF NOT EXISTS project_memory_candidate_events (
                    event_seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    project_id TEXT NOT NULL,
                    candidate_id TEXT NOT NULL,
                    event_type TEXT NOT NULL CHECK(event_type IN
                        ('PROPOSED','ACCEPTED','REJECTED')),
                    occurred_at TEXT NOT NULL,
                    memory_id TEXT,
                    review_note TEXT,
                    FOREIGN KEY(project_id, candidate_id)
                        REFERENCES project_memory_candidates(project_id, candidate_id),
                    FOREIGN KEY(project_id, memory_id)
                        REFERENCES project_memory_items(project_id, memory_id)
                );
                CREATE INDEX IF NOT EXISTS idx_project_memory_candidate_events
                    ON project_memory_candidate_events(project_id, candidate_id, event_seq);
                CREATE UNIQUE INDEX IF NOT EXISTS uq_project_memory_candidate_event_scope_seq
                    ON project_memory_candidate_events(project_id, candidate_id, event_seq);
                CREATE TABLE IF NOT EXISTS project_memory_candidate_acceptance_lineage (
                    lineage_id TEXT PRIMARY KEY,
                    project_id TEXT NOT NULL,
                    candidate_id TEXT NOT NULL,
                    memory_id TEXT NOT NULL,
                    source_id TEXT NOT NULL,
                    source_type TEXT NOT NULL,
                    source_ref TEXT NOT NULL,
                    source_digest TEXT NOT NULL,
                    acceptance_event_seq INTEGER NOT NULL,
                    accepted_at TEXT NOT NULL,
                    UNIQUE(project_id, candidate_id),
                    UNIQUE(project_id, memory_id),
                    FOREIGN KEY(project_id, candidate_id)
                        REFERENCES project_memory_candidates(project_id, candidate_id),
                    FOREIGN KEY(project_id, memory_id)
                        REFERENCES project_memory_items(project_id, memory_id),
                    FOREIGN KEY(project_id, source_id)
                        REFERENCES project_memory_sources(project_id, source_id),
                    FOREIGN KEY(project_id, memory_id)
                        REFERENCES project_memory_source_links(project_id, memory_id),
                    FOREIGN KEY(project_id, candidate_id, acceptance_event_seq)
                        REFERENCES project_memory_candidate_events(
                            project_id, candidate_id, event_seq
                        )
                );
                CREATE INDEX IF NOT EXISTS idx_candidate_acceptance_lineage_memory
                    ON project_memory_candidate_acceptance_lineage(project_id, memory_id);
                CREATE TRIGGER IF NOT EXISTS candidate_acceptance_lineage_no_update
                BEFORE UPDATE ON project_memory_candidate_acceptance_lineage BEGIN
                    SELECT RAISE(ABORT, 'Candidate acceptance lineage is append-only');
                END;
                CREATE TRIGGER IF NOT EXISTS candidate_acceptance_lineage_no_delete
                BEFORE DELETE ON project_memory_candidate_acceptance_lineage BEGIN
                    SELECT RAISE(ABORT, 'Candidate acceptance lineage is append-only');
                END;
                CREATE TRIGGER IF NOT EXISTS candidate_acceptance_lineage_validate
                BEFORE INSERT ON project_memory_candidate_acceptance_lineage
                BEGIN
                    SELECT CASE WHEN NOT EXISTS (
                        SELECT 1 FROM project_memory_source_links AS link
                        WHERE link.project_id=NEW.project_id
                          AND link.memory_id=NEW.memory_id
                          AND link.source_id=NEW.source_id
                    ) THEN RAISE(ABORT, 'Acceptance lineage source link mismatch') END;
                    SELECT CASE WHEN NOT EXISTS (
                        SELECT 1 FROM project_memory_candidate_events AS event
                        WHERE event.project_id=NEW.project_id
                          AND event.candidate_id=NEW.candidate_id
                          AND event.event_seq=NEW.acceptance_event_seq
                          AND event.event_type='ACCEPTED'
                          AND event.memory_id=NEW.memory_id
                          AND event.occurred_at=NEW.accepted_at
                    ) THEN RAISE(ABORT, 'Acceptance lineage event mismatch') END;
                    SELECT CASE WHEN NOT EXISTS (
                        SELECT 1 FROM project_memory_candidates AS candidate
                        WHERE candidate.project_id=NEW.project_id
                          AND candidate.candidate_id=NEW.candidate_id
                          AND candidate.source_id=NEW.source_id
                    ) THEN RAISE(ABORT, 'Acceptance lineage candidate source mismatch') END;
                    SELECT CASE WHEN NOT EXISTS (
                        SELECT 1 FROM project_memory_sources AS source
                        WHERE source.project_id=NEW.project_id
                          AND source.source_id=NEW.source_id
                          AND source.source_type=NEW.source_type
                          AND source.source_ref=NEW.source_ref
                          AND source.content_digest=NEW.source_digest
                    ) THEN RAISE(ABORT, 'Acceptance lineage source revision mismatch') END;
                END;
                CREATE TRIGGER IF NOT EXISTS project_memory_candidate_events_no_update
                BEFORE UPDATE ON project_memory_candidate_events BEGIN
                    SELECT RAISE(ABORT, 'Candidate events are append-only');
                END;
                CREATE TRIGGER IF NOT EXISTS project_memory_candidate_events_no_delete
                BEFORE DELETE ON project_memory_candidate_events BEGIN
                    SELECT RAISE(ABORT, 'Candidate events are append-only');
                END;
            """)
            # Existing installations created the original candidate-only CHECK.
            # Rebuild only that table when its SQL does not yet allow document offsets.
            evidence_sql = conn.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' "
                "AND name='project_memory_candidate_evidence'"
            ).fetchone()[0]
            if "document_text_chars" not in evidence_sql:
                conn.execute("BEGIN IMMEDIATE")
                conn.execute("DROP TRIGGER IF EXISTS project_memory_candidate_evidence_no_update")
                conn.execute("DROP TRIGGER IF EXISTS project_memory_candidate_evidence_no_delete")
                conn.execute("DROP INDEX IF EXISTS idx_project_memory_candidate_evidence")
                conn.execute(
                    "ALTER TABLE project_memory_candidate_evidence "
                    "RENAME TO project_memory_candidate_evidence_legacy"
                )
                conn.execute("""
                    CREATE TABLE project_memory_candidate_evidence (
                        evidence_id TEXT PRIMARY KEY,
                        project_id TEXT NOT NULL,
                        candidate_id TEXT NOT NULL,
                        rule_id TEXT NOT NULL,
                        extractor_version TEXT NOT NULL,
                        coordinate_space TEXT NOT NULL CHECK(
                            coordinate_space IN ('candidate_text_chars','document_text_chars')
                        ),
                        start_offset INTEGER NOT NULL CHECK(start_offset >= 0),
                        end_offset INTEGER NOT NULL CHECK(end_offset >= start_offset),
                        evidence_text TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        FOREIGN KEY(project_id, candidate_id)
                            REFERENCES project_memory_candidates(project_id, candidate_id)
                    )
                """)
                conn.execute("""
                    INSERT INTO project_memory_candidate_evidence
                    SELECT evidence_id,project_id,candidate_id,rule_id,extractor_version,
                           coordinate_space,start_offset,end_offset,evidence_text,created_at
                    FROM project_memory_candidate_evidence_legacy
                """)
                conn.execute("DROP TABLE project_memory_candidate_evidence_legacy")
                conn.execute("""
                    CREATE INDEX IF NOT EXISTS idx_project_memory_candidate_evidence
                    ON project_memory_candidate_evidence(project_id,candidate_id)
                """)
                conn.execute("""
                    CREATE TRIGGER project_memory_candidate_evidence_no_update
                    BEFORE UPDATE ON project_memory_candidate_evidence BEGIN
                        SELECT RAISE(ABORT, 'Candidate evidence is append-only');
                    END
                """)
                conn.execute("""
                    CREATE TRIGGER project_memory_candidate_evidence_no_delete
                    BEFORE DELETE ON project_memory_candidate_evidence BEGIN
                        SELECT RAISE(ABORT, 'Candidate evidence is append-only');
                    END
                """)
                conn.commit()

    @staticmethod
    def _candidate(row: sqlite3.Row) -> ProjectMemoryCandidate:
        return ProjectMemoryCandidate(
            candidate_id=row["candidate_id"], project_id=row["project_id"],
            source_id=row["source_id"], category=row["category"],
            content=row["content"], created_at=row["created_at"],
            status=row["status"], reviewed_at=row["reviewed_at"],
            memory_id=row["memory_id"], review_note=row["review_note"],
        )

    @staticmethod
    def _select_sql() -> str:
        return """SELECT c.*, e.event_type AS status, e.occurred_at AS reviewed_at,
                         e.memory_id, e.review_note
                  FROM project_memory_candidates AS c
                  JOIN project_memory_candidate_events AS e
                    ON e.event_seq=(
                        SELECT MAX(last.event_seq)
                        FROM project_memory_candidate_events AS last
                        WHERE last.project_id=c.project_id
                          AND last.candidate_id=c.candidate_id
                    )"""

    def propose(
        self, *, project_id: str, source_id: str, category: str, content: str,
    ) -> ProjectMemoryCandidate:
        if not isinstance(project_id, str) or not project_id.strip():
            raise ValidationError("project_id must be a non-empty string")
        if not isinstance(source_id, str) or not source_id.strip():
            raise ValidationError("source_id must be a non-empty string")
        if not isinstance(category, str) or category not in _ALLOWED_CATEGORIES:
            raise ValidationError("unsupported project memory category")
        if not isinstance(content, str) or not content.strip() or len(content) > _MAX_CONTENT:
            raise ValidationError("content must contain 1..20000 characters")

        project = project_id.strip()
        candidate = ProjectMemoryCandidate(
            candidate_id=new_id("cand"), project_id=project,
            source_id=source_id.strip(), category=category,
            content=content.strip(), created_at=utc_now(), status="PROPOSED",
            reviewed_at=None, memory_id=None, review_note=None,
        )
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            if conn.execute(
                "SELECT 1 FROM project_memory_sources WHERE project_id=? AND source_id=?",
                (project, candidate.source_id),
            ).fetchone() is None:
                raise NotFoundError("Project memory source not found")
            conn.execute(
                """INSERT INTO project_memory_candidates
                   (candidate_id,project_id,source_id,category,content,created_at)
                   VALUES(?,?,?,?,?,?)""",
                (candidate.candidate_id, project, candidate.source_id,
                 category, candidate.content, candidate.created_at),
            )
            conn.execute(
                """INSERT INTO project_memory_candidate_events
                   (project_id,candidate_id,event_type,occurred_at)
                   VALUES(?,?, 'PROPOSED', ?)""",
                (project, candidate.candidate_id, candidate.created_at),
            )
            conn.commit()
        return candidate

    def get_candidate(
        self, *, project_id: str, candidate_id: str,
    ) -> ProjectMemoryCandidate:
        if not isinstance(project_id, str) or not project_id.strip():
            raise ValidationError("project_id must be a non-empty string")
        with closing(self._connect()) as conn:
            row = conn.execute(
                self._select_sql() + " WHERE c.project_id=? AND c.candidate_id=?",
                (project_id.strip(), candidate_id),
            ).fetchone()
        if row is None:
            raise NotFoundError("Project memory candidate not found")
        return self._candidate(row)

    def list_candidates(
        self, *, project_id: str, status: str | None = None,
        limit: int = 50, offset: int = 0,
    ) -> list[ProjectMemoryCandidate]:
        if not isinstance(project_id, str) or not project_id.strip():
            raise ValidationError("project_id must be a non-empty string")
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= _MAX_PAGE:
            raise ValidationError("limit must be between 1 and 100")
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            raise ValidationError("offset must be a non-negative integer")
        if status is not None and (
            not isinstance(status, str)
            or status not in {"PROPOSED", "ACCEPTED", "REJECTED"}
        ):
            raise ValidationError("unsupported candidate status")
        sql = self._select_sql() + " WHERE c.project_id=?"
        params: list[object] = [project_id.strip()]
        if status is not None:
            sql += " AND e.event_type=?"
            params.append(status)
        sql += " ORDER BY c.created_at DESC, c.candidate_id LIMIT ? OFFSET ?"
        params.extend([limit, offset])
        with closing(self._connect()) as conn:
            rows = conn.execute(sql, params).fetchall()
        return [self._candidate(row) for row in rows]


    def list_candidate_evidence(
        self, *, project_id: str, candidate_id: str,
    ) -> list[ProjectMemoryCandidateEvidence]:
        if not isinstance(project_id, str) or not project_id.strip():
            raise ValidationError("project_id must be a non-empty string")
        if not isinstance(candidate_id, str) or not candidate_id.strip():
            raise ValidationError("candidate_id must be a non-empty string")
        with closing(self._connect()) as conn:
            rows = conn.execute(
                """SELECT * FROM project_memory_candidate_evidence
                   WHERE project_id=? AND candidate_id=?
                   ORDER BY created_at, evidence_id""",
                (project_id.strip(), candidate_id.strip()),
            ).fetchall()
        return [
            ProjectMemoryCandidateEvidence(
                evidence_id=row["evidence_id"], project_id=row["project_id"],
                candidate_id=row["candidate_id"], rule_id=row["rule_id"],
                extractor_version=row["extractor_version"],
                coordinate_space=row["coordinate_space"],
                start_offset=row["start_offset"], end_offset=row["end_offset"],
                evidence_text=row["evidence_text"], created_at=row["created_at"],
            )
            for row in rows
        ]

    def accept(
        self, *, project_id: str, candidate_id: str, review_note: str | None = None,
    ) -> ProjectMemoryItem:
        return self._review(
            project_id=project_id, candidate_id=candidate_id,
            decision="ACCEPTED", review_note=review_note,
        )

    def reject(
        self, *, project_id: str, candidate_id: str, review_note: str | None = None,
    ) -> ProjectMemoryCandidate:
        self._review(
            project_id=project_id, candidate_id=candidate_id,
            decision="REJECTED", review_note=review_note,
        )
        return self.get_candidate(project_id=project_id, candidate_id=candidate_id)

    def get_acceptance_lineage(
        self, *, project_id: str, candidate_id: str,
    ) -> ProjectMemoryCandidateAcceptanceLineage:
        if not isinstance(project_id, str) or not project_id.strip():
            raise ValidationError("project_id must be a non-empty string")
        if not isinstance(candidate_id, str) or not candidate_id.strip():
            raise ValidationError("candidate_id must be a non-empty string")
        with closing(self._connect()) as conn:
            row = conn.execute(
                """SELECT * FROM project_memory_candidate_acceptance_lineage
                   WHERE project_id=? AND candidate_id=?""",
                (project_id.strip(), candidate_id.strip()),
            ).fetchone()
        if row is None:
            raise NotFoundError("Candidate acceptance lineage not found")
        return ProjectMemoryCandidateAcceptanceLineage(
            lineage_id=row["lineage_id"], project_id=row["project_id"],
            candidate_id=row["candidate_id"], memory_id=row["memory_id"],
            source_id=row["source_id"], source_type=row["source_type"],
            source_ref=row["source_ref"], source_digest=row["source_digest"],
            acceptance_event_seq=row["acceptance_event_seq"],
            accepted_at=row["accepted_at"],
        )

    def _review(
        self, *, project_id: str, candidate_id: str,
        decision: str, review_note: str | None,
    ) -> ProjectMemoryItem | None:
        if not isinstance(project_id, str) or not project_id.strip():
            raise ValidationError("project_id must be a non-empty string")
        if not isinstance(candidate_id, str) or not candidate_id.strip():
            raise ValidationError("candidate_id must be a non-empty string")
        if review_note is not None and (
            not isinstance(review_note, str) or len(review_note) > 2000
        ):
            raise ValidationError("review_note must contain at most 2000 characters")
        project = project_id.strip()
        now = utc_now()
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                """SELECT c.*, e.event_type AS status
                   FROM project_memory_candidates AS c
                   JOIN project_memory_candidate_events AS e
                     ON e.event_seq=(
                        SELECT MAX(last.event_seq)
                        FROM project_memory_candidate_events AS last
                        WHERE last.project_id=c.project_id
                          AND last.candidate_id=c.candidate_id
                     )
                   WHERE c.project_id=? AND c.candidate_id=?""",
                (project, candidate_id.strip()),
            ).fetchone()
            if row is None:
                raise NotFoundError("Project memory candidate not found")
            if row["status"] != "PROPOSED":
                raise ConflictError("Only proposed candidates can be reviewed")
            item = None
            memory_id = None
            if decision == "ACCEPTED":
                source = conn.execute(
                    """SELECT source_type, source_ref, content_digest
                       FROM project_memory_sources
                       WHERE project_id=? AND source_id=?""",
                    (project, row["source_id"]),
                ).fetchone()
                if source is None:
                    raise NotFoundError("Registered source not found")
                memory_id = new_id("mem")
                item = ProjectMemoryItem(
                    memory_id=memory_id, project_id=project,
                    category=row["category"], content=row["content"],
                    source_type=source["source_type"], source_ref=source["source_ref"],
                    source_digest=source["content_digest"],
                    supersedes_memory_id=None, created_at=now,
                )
                conn.execute(
                    """INSERT INTO project_memory_items
                       (memory_id,project_id,category,content,source_type,source_ref,
                        source_digest,supersedes_memory_id,created_at)
                       VALUES(?,?,?,?,?,?,?,?,?)""",
                    (item.memory_id, item.project_id, item.category, item.content,
                     item.source_type, item.source_ref, item.source_digest, None, now),
                )
                conn.execute(
                    """INSERT INTO project_memory_source_links
                       (project_id,memory_id,source_id,linked_at) VALUES(?,?,?,?)""",
                    (project, memory_id, row["source_id"], now),
                )
            event_cursor = conn.execute(
                """INSERT INTO project_memory_candidate_events
                   (project_id,candidate_id,event_type,occurred_at,memory_id,review_note)
                   VALUES(?,?,?,?,?,?)""",
                (project, row["candidate_id"], decision, now, memory_id,
                 review_note.strip() if review_note else None),
            )
            if decision == "ACCEPTED":
                event_seq = int(event_cursor.lastrowid)
                # The source link must point to the same source revision captured
                # from the candidate's registered source, not merely the same memory.
                link = conn.execute(
                    """SELECT source_id FROM project_memory_source_links
                       WHERE project_id=? AND memory_id=?""",
                    (project, memory_id),
                ).fetchone()
                if link is None or link["source_id"] != row["source_id"]:
                    raise ConflictError(
                        "Accepted memory is not linked to the candidate's exact source"
                    )
                lineage_id = new_id("accl")
                conn.execute(
                    """INSERT INTO project_memory_candidate_acceptance_lineage
                       (lineage_id,project_id,candidate_id,memory_id,source_id,
                        source_type,source_ref,source_digest,acceptance_event_seq,accepted_at)
                       VALUES(?,?,?,?,?,?,?,?,?,?)""",
                    (lineage_id, project, row["candidate_id"], memory_id,
                     row["source_id"], source["source_type"], source["source_ref"],
                     source["content_digest"], event_seq, now),
                )
            conn.commit()
            return item
