"""Immutable, project-scoped source evidence attached to contradiction review cases.

This registry stores provenance metadata and extracted-text coordinates, never
document bytes. It does not claim that a source artifact remains externally
available or that its contents have been independently authenticated.
"""
from __future__ import annotations

import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from .errors import ConflictError, NotFoundError, ValidationError
from .models import new_id, utc_now

_SIDES = frozenset({"LEFT", "RIGHT"})
_STATUSES = frozenset({
    "DOCUMENT_RANGE_RESOLVED",
    "SOURCE_REVISION_ONLY",
    "LEGACY_UNRESOLVED",
})
_COORDINATE_SPACES = frozenset({"document_text_chars", "candidate_text_chars"})
_MAX_REF = 2048
_MAX_EVIDENCE = 20000


@dataclass(frozen=True, slots=True)
class ContradictionCaseEvidence:
    evidence_id: str
    project_id: str
    case_id: str
    side: str
    provenance_status: str
    source_id: str | None
    source_ref: str
    content_digest: str | None
    media_type: str | None
    coordinate_space: str | None
    start_offset: int | None
    end_offset: int | None
    evidence_text: str | None
    recorded_at: str


class ProjectMemoryContradictionEvidenceStore:
    """Append-only evidence metadata for one side of a contradiction case."""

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
            required = {
                "projects", "project_contradiction_review_cases",
                "project_memory_sources",
            }
            present = {
                row["name"] for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            missing = sorted(required - present)
            if missing:
                raise RuntimeError(
                    "Initialize SCC project memory, source registry and contradiction "
                    f"review queue first; missing tables: {', '.join(missing)}"
                )
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS project_contradiction_case_evidence (
                    evidence_id TEXT PRIMARY KEY,
                    project_id TEXT NOT NULL,
                    case_id TEXT NOT NULL,
                    side TEXT NOT NULL CHECK(side IN ('LEFT','RIGHT')),
                    provenance_status TEXT NOT NULL CHECK(provenance_status IN
                        ('DOCUMENT_RANGE_RESOLVED','SOURCE_REVISION_ONLY','LEGACY_UNRESOLVED')),
                    source_id TEXT,
                    source_ref TEXT NOT NULL,
                    content_digest TEXT,
                    media_type TEXT,
                    coordinate_space TEXT CHECK(coordinate_space IN
                        ('document_text_chars','candidate_text_chars')),
                    start_offset INTEGER CHECK(start_offset IS NULL OR start_offset >= 0),
                    end_offset INTEGER CHECK(end_offset IS NULL OR end_offset >= start_offset),
                    evidence_text TEXT,
                    recorded_at TEXT NOT NULL,
                    UNIQUE(project_id, case_id, side),
                    FOREIGN KEY(project_id, case_id)
                        REFERENCES project_contradiction_review_cases(project_id, case_id),
                    FOREIGN KEY(project_id, source_id)
                        REFERENCES project_memory_sources(project_id, source_id),
                    CHECK(
                        (coordinate_space IS NULL AND start_offset IS NULL
                         AND end_offset IS NULL AND evidence_text IS NULL)
                        OR
                        (coordinate_space IS NOT NULL AND start_offset IS NOT NULL
                         AND end_offset IS NOT NULL AND evidence_text IS NOT NULL)
                    )
                );
                CREATE INDEX IF NOT EXISTS idx_contradiction_case_evidence_scope
                    ON project_contradiction_case_evidence(project_id, case_id);
                CREATE TRIGGER IF NOT EXISTS contradiction_case_evidence_no_update
                BEFORE UPDATE ON project_contradiction_case_evidence BEGIN
                    SELECT RAISE(ABORT, 'Contradiction case evidence is append-only');
                END;
                CREATE TRIGGER IF NOT EXISTS contradiction_case_evidence_no_delete
                BEFORE DELETE ON project_contradiction_case_evidence BEGIN
                    SELECT RAISE(ABORT, 'Contradiction case evidence is append-only');
                END;
            """)

    @staticmethod
    def _item(row: sqlite3.Row) -> ContradictionCaseEvidence:
        return ContradictionCaseEvidence(
            evidence_id=row["evidence_id"], project_id=row["project_id"],
            case_id=row["case_id"], side=row["side"],
            provenance_status=row["provenance_status"], source_id=row["source_id"],
            source_ref=row["source_ref"], content_digest=row["content_digest"],
            media_type=row["media_type"], coordinate_space=row["coordinate_space"],
            start_offset=row["start_offset"], end_offset=row["end_offset"],
            evidence_text=row["evidence_text"], recorded_at=row["recorded_at"],
        )

    def record_evidence(
        self, *, project_id: str, case_id: str, side: str,
        provenance_status: str, source_ref: str, source_id: str | None = None,
        content_digest: str | None = None, media_type: str | None = None,
        coordinate_space: str | None = None, start_offset: int | None = None,
        end_offset: int | None = None, evidence_text: str | None = None,
    ) -> tuple[ContradictionCaseEvidence, bool]:
        if not isinstance(project_id, str) or not project_id.strip():
            raise ValidationError("project_id must be a non-empty string")
        if not isinstance(case_id, str) or not case_id.strip():
            raise ValidationError("case_id must be a non-empty string")
        if side not in _SIDES:
            raise ValidationError("side must be LEFT or RIGHT")
        if provenance_status not in _STATUSES:
            raise ValidationError("unsupported provenance_status")
        if not isinstance(source_ref, str) or not source_ref.strip() or len(source_ref) > _MAX_REF:
            raise ValidationError("source_ref must contain 1..2048 characters")
        if source_id is not None and (not isinstance(source_id, str) or not source_id.strip()):
            raise ValidationError("source_id must be a non-empty string or None")
        if content_digest is not None and (
            not isinstance(content_digest, str) or len(content_digest) != 64
            or any(char not in "0123456789abcdef" for char in content_digest)
        ):
            raise ValidationError("content_digest must be a lowercase SHA-256 digest or None")
        if media_type is not None and (
            not isinstance(media_type, str) or not media_type.strip() or len(media_type) > 128
        ):
            raise ValidationError("media_type must contain 1..128 characters or be None")

        coordinates = (coordinate_space, start_offset, end_offset, evidence_text)
        if all(value is None for value in coordinates):
            if provenance_status == "DOCUMENT_RANGE_RESOLVED":
                raise ValidationError("document range status requires coordinates and evidence text")
        elif any(value is None for value in coordinates):
            raise ValidationError("coordinate space, offsets and evidence_text must be supplied together")
        else:
            if coordinate_space not in _COORDINATE_SPACES:
                raise ValidationError("unsupported coordinate_space")
            if (isinstance(start_offset, bool) or not isinstance(start_offset, int)
                or isinstance(end_offset, bool) or not isinstance(end_offset, int)
                or start_offset < 0 or end_offset < start_offset):
                raise ValidationError("invalid evidence character offsets")
            if not isinstance(evidence_text, str) or not evidence_text.strip() or len(evidence_text) > _MAX_EVIDENCE:
                raise ValidationError("evidence_text must contain 1..20000 characters")
            if end_offset - start_offset != len(evidence_text):
                raise ValidationError("evidence offsets must match evidence_text character length")
            if provenance_status != "DOCUMENT_RANGE_RESOLVED":
                raise ValidationError("coordinates require DOCUMENT_RANGE_RESOLVED status")

        if provenance_status == "LEGACY_UNRESOLVED" and source_id is not None:
            raise ValidationError("legacy unresolved evidence cannot claim a source_id")
        if provenance_status == "SOURCE_REVISION_ONLY" and (
            source_id is None or content_digest is None
        ):
            raise ValidationError("source revision status requires source_id and content_digest")
        if provenance_status == "DOCUMENT_RANGE_RESOLVED" and (
            source_id is None or content_digest is None
        ):
            raise ValidationError("document range status requires source_id and content_digest")

        project = project_id.strip()
        case = case_id.strip()
        values = (
            project, case, side, provenance_status, source_id.strip() if source_id else None,
            source_ref.strip(), content_digest, media_type.strip() if media_type else None,
            coordinate_space, start_offset, end_offset, evidence_text,
        )
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            if conn.execute(
                "SELECT 1 FROM project_contradiction_review_cases WHERE project_id=? AND case_id=?",
                (project, case),
            ).fetchone() is None:
                raise NotFoundError("Contradiction review case not found")
            existing = conn.execute(
                """SELECT * FROM project_contradiction_case_evidence
                   WHERE project_id=? AND case_id=? AND side=?""",
                (project, case, side),
            ).fetchone()
            if existing is not None:
                current = self._item(existing)
                expected = (
                    current.project_id, current.case_id, current.side,
                    current.provenance_status, current.source_id, current.source_ref,
                    current.content_digest, current.media_type, current.coordinate_space,
                    current.start_offset, current.end_offset, current.evidence_text,
                )
                if expected != values:
                    raise ConflictError("contradiction case evidence already exists with different provenance")
                conn.commit()
                return current, False

            if source_id is not None and conn.execute(
                "SELECT 1 FROM project_memory_sources WHERE project_id=? AND source_id=?",
                (project, source_id.strip()),
            ).fetchone() is None:
                raise NotFoundError("Project memory source revision not found")

            item_id = new_id("cev")
            recorded = utc_now()
            conn.execute(
                """INSERT INTO project_contradiction_case_evidence
                   (evidence_id,project_id,case_id,side,provenance_status,source_id,
                    source_ref,content_digest,media_type,coordinate_space,start_offset,
                    end_offset,evidence_text,recorded_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (item_id, *values, recorded),
            )
            row = conn.execute(
                """SELECT * FROM project_contradiction_case_evidence
                   WHERE evidence_id=?""", (item_id,),
            ).fetchone()
            conn.commit()
        return self._item(row), True

    def list_case_evidence(
        self, *, project_id: str, case_id: str,
    ) -> list[ContradictionCaseEvidence]:
        if not isinstance(project_id, str) or not project_id.strip():
            raise ValidationError("project_id must be a non-empty string")
        if not isinstance(case_id, str) or not case_id.strip():
            raise ValidationError("case_id must be a non-empty string")
        with closing(self._connect()) as conn:
            rows = conn.execute(
                """SELECT * FROM project_contradiction_case_evidence
                   WHERE project_id=? AND case_id=? ORDER BY side""",
                (project_id.strip(), case_id.strip()),
            ).fetchall()
        return [self._item(row) for row in rows]
