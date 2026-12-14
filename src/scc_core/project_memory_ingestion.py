"""Atomic, idempotent ingestion of bounded UTF-8 project documents.

Source registration, candidate proposals, and the completed ingestion receipt
are committed in one SQLite transaction. Repeating the same project/source/
content/media-type/pipeline revision returns the original candidates.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from .errors import NotFoundError, ValidationError
from .models import new_id, utc_now
from .project_memory_candidates import (
    ProjectMemoryCandidate,
    ProjectMemoryCandidateStore,
)
from .project_memory_sources import ProjectMemorySource, ProjectMemorySourceStore
from .project_memory_extraction import RuleBasedProjectMemoryExtractor

_MAX_DOCUMENT_BYTES = 1_000_000
_MAX_CANDIDATES = 1_000
_MAX_CANDIDATE_CHARS = 20_000
_MAX_REF = 2048
_MAX_TITLE = 512
_PIPELINE_VERSION = "paragraph-structured-v2-document-offsets-rule-extractor-v1"
_ALLOWED_MEDIA_TYPES = frozenset({
    "text/plain", "text/markdown", "text/csv",
})


@dataclass(frozen=True, slots=True)
class ProjectMemoryIngestionResult:
    source: ProjectMemorySource
    content_digest: str
    byte_length: int
    candidates: tuple[ProjectMemoryCandidate, ...]
    ingestion_id: str
    reused: bool


class ProjectMemoryIngestionService:
    """Atomically ingest documents into typed, evidence-backed review proposals.

    Classification is conservative and deterministic. Every proposal remains
    PROPOSED; this service never accepts memory or invokes a model.
    """

    def __init__(
        self,
        sources: ProjectMemorySourceStore,
        candidates: ProjectMemoryCandidateStore,
    ) -> None:
        self.sources = sources
        self.candidates = candidates
        source_db = self._database_identity(sources.database)
        candidate_db = self._database_identity(candidates.database)
        if source_db != candidate_db:
            raise ValidationError(
                "source registry and candidate store must use the same SQLite database"
            )
        if source_db == ":memory:":
            raise ValidationError(
                "atomic ingestion requires a shared file-backed SQLite database"
            )
        self.database = source_db
        self._initialize()

    @staticmethod
    def _database_identity(database: str) -> str:
        if database == ":memory:":
            return database
        return str(Path(database).expanduser().resolve())

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(
            self.database, timeout=10.0, isolation_level=None
        )
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=10000")
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=FULL")
        return conn

    def _initialize(self) -> None:
        with closing(self._connect()) as conn:
            required = {
                "projects", "project_memory_sources",
                "project_memory_candidates", "project_memory_candidate_events",
            }
            present = {
                row["name"] for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            missing = sorted(required - present)
            if missing:
                raise RuntimeError(
                    "Initialize SCC core, source registry, and candidate store first; "
                    f"missing tables: {', '.join(missing)}"
                )
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS project_memory_ingestion_runs (
                    ingestion_id TEXT PRIMARY KEY,
                    project_id TEXT NOT NULL REFERENCES projects(project_id),
                    source_id TEXT NOT NULL,
                    source_ref TEXT NOT NULL,
                    content_digest TEXT NOT NULL,
                    media_type TEXT NOT NULL,
                    pipeline_version TEXT NOT NULL,
                    candidate_ids_json TEXT NOT NULL,
                    completed_at TEXT NOT NULL,
                    UNIQUE(
                        project_id, source_ref, content_digest,
                        media_type, pipeline_version
                    ),
                    FOREIGN KEY(project_id, source_id)
                        REFERENCES project_memory_sources(project_id, source_id)
                );
                CREATE INDEX IF NOT EXISTS idx_project_memory_ingestion_scope
                    ON project_memory_ingestion_runs(project_id, completed_at DESC);
                CREATE TRIGGER IF NOT EXISTS project_memory_ingestion_runs_no_update
                BEFORE UPDATE ON project_memory_ingestion_runs BEGIN
                    SELECT RAISE(ABORT, 'Project memory ingestion receipts are immutable');
                END;
                CREATE TRIGGER IF NOT EXISTS project_memory_ingestion_runs_no_delete
                BEFORE DELETE ON project_memory_ingestion_runs BEGIN
                    SELECT RAISE(ABORT, 'Project memory ingestion receipts are immutable');
                END;
            """)

    @staticmethod
    def _document_bytes(content: str | bytes) -> bytes:
        if isinstance(content, str):
            try:
                raw = content.encode("utf-8", errors="strict")
            except UnicodeEncodeError as exc:
                raise ValidationError("document text must be valid UTF-8") from exc
        elif isinstance(content, bytes):
            raw = content
        else:
            raise ValidationError("document content must be str or bytes")

        if not raw:
            raise ValidationError("document content cannot be empty")
        if len(raw) > _MAX_DOCUMENT_BYTES:
            raise ValidationError("document exceeds the 1,000,000-byte limit")
        if b"\x00" in raw:
            raise ValidationError("binary or NUL-containing documents are not supported")
        return raw

    @staticmethod
    def _extract_paragraphs(text: str) -> list[tuple[str, int, int]]:
        """Return bounded excerpts with offsets in the exact supplied text."""
        chunks: list[tuple[str, int, int]] = []
        paragraph_start: int | None = None
        paragraph_end: int | None = None
        offset = 0

        def flush(start: int | None, end: int | None) -> None:
            if start is None or end is None:
                return
            while start < end and text[start].isspace():
                start += 1
            while end > start and text[end - 1].isspace():
                end -= 1
            while start < end:
                proposed_end = min(start + _MAX_CANDIDATE_CHARS, end)
                if proposed_end < end:
                    boundary = text.rfind(" ", start, proposed_end + 1)
                    if boundary > start:
                        proposed_end = boundary
                while proposed_end > start and text[proposed_end - 1].isspace():
                    proposed_end -= 1
                if proposed_end == start:
                    proposed_end = min(start + _MAX_CANDIDATE_CHARS, end)
                chunks.append((text[start:proposed_end], start, proposed_end))
                start = proposed_end
                while start < end and text[start].isspace():
                    start += 1

        for line in text.splitlines(keepends=True):
            line_body = line.rstrip("\r\n")
            is_blank = not line_body.strip()
            line_start = offset
            line_end = offset + len(line)
            if is_blank:
                flush(paragraph_start, paragraph_end)
                paragraph_start = None
                paragraph_end = None
            else:
                if paragraph_start is None:
                    paragraph_start = line_start
                paragraph_end = line_end
            offset = line_end

        if offset < len(text):
            line_body = text[offset:].rstrip("\r\n")
            if line_body.strip():
                if paragraph_start is None:
                    paragraph_start = offset
                paragraph_end = len(text)
        flush(paragraph_start, paragraph_end)

        if len(chunks) > _MAX_CANDIDATES:
            raise ValidationError("document produces more than 1,000 candidate excerpts")
        return chunks

    @staticmethod
    def _validate_metadata(
        *, project_id: str, source_ref: str, title: str, media_type: str,
    ) -> tuple[str, str, str, str]:
        if not isinstance(project_id, str) or not project_id.strip():
            raise ValidationError("project_id must be a non-empty string")
        if not isinstance(source_ref, str) or not source_ref.strip() or len(source_ref) > _MAX_REF:
            raise ValidationError("source_ref must contain 1..2048 characters")
        if not isinstance(title, str) or not title.strip() or len(title) > _MAX_TITLE:
            raise ValidationError("title must contain 1..512 characters")
        if not isinstance(media_type, str):
            raise ValidationError("media_type must be a supported text media type")
        normalized_type = media_type.split(";", 1)[0].strip().lower()
        if normalized_type not in _ALLOWED_MEDIA_TYPES:
            raise ValidationError(
                "unsupported media_type; supported: text/plain, text/markdown, text/csv"
            )
        return (
            project_id.strip(), source_ref.strip(), title.strip(), normalized_type
        )

    def ingest_text_document(
        self,
        *,
        project_id: str,
        source_ref: str,
        title: str,
        content: str | bytes,
        media_type: str = "text/plain",
    ) -> ProjectMemoryIngestionResult:
        project, ref, clean_title, normalized_type = self._validate_metadata(
            project_id=project_id, source_ref=source_ref,
            title=title, media_type=media_type,
        )
        raw = self._document_bytes(content)
        digest = hashlib.sha256(raw).hexdigest()
        try:
            decoded = raw.decode("utf-8", errors="strict")
        except UnicodeDecodeError as exc:
            raise ValidationError("document must be UTF-8 encoded") from exc
        excerpts = self._extract_paragraphs(decoded)
        if not excerpts:
            raise ValidationError("document contains no non-empty paragraphs")
        return self._ingest_prepared_document(
            project=project, ref=ref, clean_title=clean_title,
            normalized_type=normalized_type, raw=raw, digest=digest,
            excerpts=excerpts, pipeline_version=_PIPELINE_VERSION,
        )

    def ingest_document(
        self,
        *,
        project_id: str,
        source_ref: str,
        title: str,
        content: bytes,
        media_type: str,
    ) -> ProjectMemoryIngestionResult:
        """Extract and stage PDF/DOCX bytes; never accepts paths or URLs."""
        from .document_readers import (
            DOCX_MEDIA_TYPE, PDF_MEDIA_TYPE, ProjectMemoryDocumentReader,
        )
        project, ref, clean_title = self._validate_common_metadata(
            project_id=project_id, source_ref=source_ref, title=title,
        )
        normalized_type = (
            media_type.split(";", 1)[0].strip().lower()
            if isinstance(media_type, str) else ""
        )
        if normalized_type not in {DOCX_MEDIA_TYPE, PDF_MEDIA_TYPE}:
            raise ValidationError("supported binary documents are PDF and DOCX")
        extracted = ProjectMemoryDocumentReader().read(
            content, media_type=normalized_type,
        )
        raw = content
        digest = extracted.content_digest
        excerpts = self._extract_paragraphs(extracted.text)
        if not excerpts:
            raise ValidationError("document contains no non-empty extractable paragraphs")
        return self._ingest_prepared_document(
            project=project, ref=ref, clean_title=clean_title,
            normalized_type=normalized_type, raw=raw, digest=digest,
            excerpts=excerpts,
            pipeline_version=f"paragraph-structured-v3-document-offsets-{extracted.parser_version}-rule-extractor-v1",
        )

    @staticmethod
    def _validate_common_metadata(
        *, project_id: str, source_ref: str, title: str,
    ) -> tuple[str, str, str]:
        if not isinstance(project_id, str) or not project_id.strip():
            raise ValidationError("project_id must be a non-empty string")
        if not isinstance(source_ref, str) or not source_ref.strip() or len(source_ref) > _MAX_REF:
            raise ValidationError("source_ref must contain 1..2048 characters")
        if not isinstance(title, str) or not title.strip() or len(title) > _MAX_TITLE:
            raise ValidationError("title must contain 1..512 characters")
        return project_id.strip(), source_ref.strip(), title.strip()

    def _ingest_prepared_document(
        self, *, project: str, ref: str, clean_title: str,
        normalized_type: str, raw: bytes, digest: str,
        excerpts: list[tuple[str, int, int]], pipeline_version: str,
    ) -> ProjectMemoryIngestionResult:
        now = utc_now()
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")

            existing_run = conn.execute(
                """SELECT * FROM project_memory_ingestion_runs
                   WHERE project_id=? AND source_ref=? AND content_digest=?
                     AND media_type=? AND pipeline_version=?""",
                (project, ref, digest, normalized_type, pipeline_version),
            ).fetchone()

            if existing_run is not None:
                source_row = conn.execute(
                    """SELECT * FROM project_memory_sources
                       WHERE project_id=? AND source_id=?""",
                    (project, existing_run["source_id"]),
                ).fetchone()
                candidate_ids = json.loads(existing_run["candidate_ids_json"])
                candidate_rows = []
                for candidate_id in candidate_ids:
                    row = conn.execute(
                        """SELECT c.*, e.event_type AS status,
                                  e.occurred_at AS reviewed_at,
                                  e.memory_id, e.review_note
                           FROM project_memory_candidates AS c
                           JOIN project_memory_candidate_events AS e
                             ON e.event_seq=(
                                SELECT MAX(last.event_seq)
                                FROM project_memory_candidate_events AS last
                                WHERE last.project_id=c.project_id
                                  AND last.candidate_id=c.candidate_id
                             )
                           WHERE c.project_id=? AND c.candidate_id=?""",
                        (project, candidate_id),
                    ).fetchone()
                    if row is None:
                        raise RuntimeError(
                            "Ingestion receipt references a missing candidate"
                        )
                    candidate_rows.append(row)
                conn.commit()
                source = self.sources._source(source_row)
                candidates = tuple(
                    self.candidates._candidate(row) for row in candidate_rows
                )
                return ProjectMemoryIngestionResult(
                    source=source, content_digest=digest,
                    byte_length=len(raw), candidates=candidates,
                    ingestion_id=existing_run["ingestion_id"], reused=True,
                )

            if conn.execute(
                "SELECT 1 FROM projects WHERE project_id=?", (project,)
            ).fetchone() is None:
                raise NotFoundError("SCC project not found")

            source_row = conn.execute(
                """SELECT * FROM project_memory_sources
                   WHERE project_id=? AND source_type='DOCUMENT'
                     AND source_ref=? AND content_digest=?""",
                (project, ref, digest),
            ).fetchone()
            if source_row is None:
                source = ProjectMemorySource(
                    source_id=new_id("src"), project_id=project,
                    source_type="DOCUMENT", source_ref=ref,
                    title=clean_title, media_type=normalized_type,
                    content_digest=digest, registered_at=now,
                )
                conn.execute(
                    """INSERT INTO project_memory_sources
                       (source_id,project_id,source_type,source_ref,title,
                        media_type,content_digest,registered_at)
                       VALUES(?,?,?,?,?,?,?,?)""",
                    (source.source_id, source.project_id, source.source_type,
                     source.source_ref, source.title, source.media_type,
                     source.content_digest, source.registered_at),
                )
            else:
                source = self.sources._source(source_row)

            staged: list[ProjectMemoryCandidate] = []
            extractor = RuleBasedProjectMemoryExtractor()
            for excerpt, document_start, document_end in excerpts:
                proposal = extractor.extract(excerpt)[0]
                candidate = ProjectMemoryCandidate(
                    candidate_id=new_id("cand"), project_id=project,
                    source_id=source.source_id, category=proposal.category,
                    content=proposal.content, created_at=now, status="PROPOSED",
                    reviewed_at=None, memory_id=None, review_note=None,
                )
                conn.execute(
                    """INSERT INTO project_memory_candidates
                       (candidate_id,project_id,source_id,category,content,created_at)
                       VALUES(?,?,?,?,?,?)""",
                    (candidate.candidate_id, project, source.source_id,
                     proposal.category, proposal.content, now),
                )
                conn.execute(
                    """INSERT INTO project_memory_candidate_evidence
                       (evidence_id,project_id,candidate_id,rule_id,extractor_version,
                        coordinate_space,start_offset,end_offset,evidence_text,created_at)
                       VALUES(?,?,?,?,?,?,?,?,?,?)""",
                    (new_id("evi"), project, candidate.candidate_id,
                     proposal.rule_id, proposal.extractor_version,
                     "document_text_chars", document_start + proposal.start_offset,
                     document_start + proposal.end_offset, proposal.evidence_text, now),
                )
                conn.execute(
                    """INSERT INTO project_memory_candidate_events
                       (project_id,candidate_id,event_type,occurred_at)
                       VALUES(?,?,'PROPOSED',?)""",
                    (project, candidate.candidate_id, now),
                )
                staged.append(candidate)

            ingestion_id = new_id("ing")
            conn.execute(
                """INSERT INTO project_memory_ingestion_runs
                   (ingestion_id,project_id,source_id,source_ref,content_digest,
                    media_type,pipeline_version,candidate_ids_json,completed_at)
                   VALUES(?,?,?,?,?,?,?,?,?)""",
                (ingestion_id, project, source.source_id, ref, digest,
                 normalized_type, pipeline_version,
                 json.dumps([item.candidate_id for item in staged]),
                 now),
            )
            conn.commit()

        return ProjectMemoryIngestionResult(
            source=source, content_digest=digest, byte_length=len(raw),
            candidates=tuple(staged), ingestion_id=ingestion_id, reused=False,
        )
