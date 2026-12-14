"""Immutable links from contradiction evidence to ingestion and extraction records."""
from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from .errors import ConflictError, NotFoundError, ValidationError
from .models import new_id, utc_now


@dataclass(frozen=True, slots=True)
class ContradictionEvidenceLineage:
    lineage_id: str
    project_id: str
    evidence_id: str
    record_type: str
    record_id: str
    ingestion_id: str
    pipeline_version: str
    rule_id: str | None
    extractor_version: str | None
    recorded_at: str


class ProjectMemoryContradictionLineageStore:
    """Append-only lineage from case evidence to its ingestion receipt."""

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
                "project_contradiction_case_evidence",
                "project_memory_candidates",
            }
            present = {
                row["name"] for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            missing = sorted(required - present)
            if missing:
                raise RuntimeError(
                    "Initialize contradiction evidence and document ingestion first; "
                    f"missing tables: {', '.join(missing)}"
                )
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS project_contradiction_evidence_lineage (
                    lineage_id TEXT PRIMARY KEY,
                    project_id TEXT NOT NULL,
                    evidence_id TEXT NOT NULL,
                    record_type TEXT NOT NULL CHECK(record_type IN ('CANDIDATE','MEMORY')),
                    record_id TEXT NOT NULL,
                    ingestion_id TEXT NOT NULL,
                    pipeline_version TEXT NOT NULL,
                    rule_id TEXT,
                    extractor_version TEXT,
                    recorded_at TEXT NOT NULL,
                    UNIQUE(project_id, evidence_id),
                    FOREIGN KEY(evidence_id)
                        REFERENCES project_contradiction_case_evidence(evidence_id),
                    FOREIGN KEY(project_id, ingestion_id)
                        REFERENCES project_memory_ingestion_runs(project_id, ingestion_id),
                    FOREIGN KEY(project_id, record_id)
                        REFERENCES project_memory_candidates(project_id, candidate_id)
                );
                CREATE INDEX IF NOT EXISTS idx_contradiction_lineage_ingestion
                    ON project_contradiction_evidence_lineage(project_id, ingestion_id);
                CREATE TRIGGER IF NOT EXISTS contradiction_lineage_no_update
                BEFORE UPDATE ON project_contradiction_evidence_lineage BEGIN
                    SELECT RAISE(ABORT, 'Contradiction evidence lineage is append-only');
                END;
                CREATE TRIGGER IF NOT EXISTS contradiction_lineage_no_delete
                BEFORE DELETE ON project_contradiction_evidence_lineage BEGIN
                    SELECT RAISE(ABORT, 'Contradiction evidence lineage is append-only');
                END;
            """)
            conn.execute(
                """CREATE UNIQUE INDEX IF NOT EXISTS uq_project_memory_candidates_scope_id
                   ON project_memory_candidates(project_id, candidate_id)"""
            )
            if "project_memory_ingestion_runs" in present:
                conn.execute(
                    """CREATE UNIQUE INDEX IF NOT EXISTS uq_project_memory_ingestion_scope_id
                       ON project_memory_ingestion_runs(project_id, ingestion_id)"""
                )

    def record_candidate_lineage(
        self, *, project_id: str, evidence_id: str, candidate_id: str,
    ) -> tuple[ContradictionEvidenceLineage, bool]:
        for name, value in (
            ("project_id", project_id), ("evidence_id", evidence_id),
            ("candidate_id", candidate_id),
        ):
            if not isinstance(value, str) or not value.strip():
                raise ValidationError(f"{name} must be a non-empty string")
        project, evidence, candidate = (
            project_id.strip(), evidence_id.strip(), candidate_id.strip()
        )
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            evidence_row = conn.execute(
                """SELECT * FROM project_contradiction_case_evidence
                   WHERE project_id=? AND evidence_id=?""",
                (project, evidence),
            ).fetchone()
            if evidence_row is None:
                raise NotFoundError("Contradiction evidence not found in project")
            candidate_row = conn.execute(
                """SELECT * FROM project_memory_candidates
                   WHERE project_id=? AND candidate_id=?""",
                (project, candidate),
            ).fetchone()
            if candidate_row is None:
                raise NotFoundError("Project memory candidate not found")
            if conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='project_memory_ingestion_runs'"
            ).fetchone() is None:
                raise NotFoundError("No document ingestion receipts are available")
            conn.execute(
                """CREATE UNIQUE INDEX IF NOT EXISTS uq_project_memory_ingestion_scope_id
                   ON project_memory_ingestion_runs(project_id, ingestion_id)"""
            )
            receipts = conn.execute(
                """SELECT * FROM project_memory_ingestion_runs
                   WHERE project_id=? AND source_id=? ORDER BY completed_at DESC""",
                (project, candidate_row["source_id"]),
            ).fetchall()
            receipt = next((
                row for row in receipts
                if candidate in json.loads(row["candidate_ids_json"])
            ), None)
            if receipt is None:
                raise NotFoundError(
                    "No immutable ingestion receipt contains this candidate"
                )
            candidate_evidence = conn.execute(
                """SELECT rule_id,extractor_version
                   FROM project_memory_candidate_evidence
                   WHERE project_id=? AND candidate_id=?
                   ORDER BY created_at,evidence_id LIMIT 1""",
                (project, candidate),
            ).fetchone()
            rule_id = candidate_evidence["rule_id"] if candidate_evidence else None
            extractor_version = (
                candidate_evidence["extractor_version"]
                if candidate_evidence else None
            )
            values = (
                project, evidence, "CANDIDATE", candidate,
                receipt["ingestion_id"], receipt["pipeline_version"],
                rule_id, extractor_version,
            )
            existing = conn.execute(
                """SELECT * FROM project_contradiction_evidence_lineage
                   WHERE project_id=? AND evidence_id=?""",
                (project, evidence),
            ).fetchone()
            if existing is not None:
                item = self._item(existing)
                actual = (
                    item.project_id, item.evidence_id, item.record_type,
                    item.record_id, item.ingestion_id, item.pipeline_version,
                    item.rule_id, item.extractor_version,
                )
                if actual != values:
                    raise ConflictError("Evidence lineage already exists with different origin")
                conn.commit()
                return item, False
            lineage_id = new_id("lin")
            recorded = utc_now()
            conn.execute(
                """INSERT INTO project_contradiction_evidence_lineage
                   (lineage_id,project_id,evidence_id,record_type,record_id,
                    ingestion_id,pipeline_version,rule_id,extractor_version,recorded_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?)""",
                (lineage_id, *values, recorded),
            )
            row = conn.execute(
                "SELECT * FROM project_contradiction_evidence_lineage WHERE lineage_id=?",
                (lineage_id,),
            ).fetchone()
            conn.commit()
        return self._item(row), True

    @staticmethod
    def _item(row: sqlite3.Row) -> ContradictionEvidenceLineage:
        return ContradictionEvidenceLineage(
            lineage_id=row["lineage_id"], project_id=row["project_id"],
            evidence_id=row["evidence_id"], record_type=row["record_type"],
            record_id=row["record_id"], ingestion_id=row["ingestion_id"],
            pipeline_version=row["pipeline_version"], rule_id=row["rule_id"],
            extractor_version=row["extractor_version"], recorded_at=row["recorded_at"],
        )

    def list_for_evidence(
        self, *, project_id: str, evidence_id: str,
    ) -> list[ContradictionEvidenceLineage]:
        with closing(self._connect()) as conn:
            rows = conn.execute(
                """SELECT * FROM project_contradiction_evidence_lineage
                   WHERE project_id=? AND evidence_id=?""",
                (project_id, evidence_id),
            ).fetchall()
        return [self._item(row) for row in rows]
