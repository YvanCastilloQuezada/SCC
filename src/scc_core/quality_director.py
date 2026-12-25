"""SCC-owned Quality & Continuous Improvement Director (QCID).

QCID records quality evidence and independent verification. It does not
authorize execution, change policy, approve budgets, or accept business
deliverables. Gate state is a derived recommendation for SCC governance.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .errors import ConflictError, NotFoundError, ValidationError
from .models import new_id, utc_now
from .lifecycle_stages import LIFECYCLE_STAGE_IDS, require_lifecycle_stage_id

_SEVERITIES = {"INFO", "LOW", "MEDIUM", "HIGH", "CRITICAL"}
_STATUSES = {"OPEN", "MITIGATED", "ACCEPTED_RISK"}
_MAX_TEXT = 12_000


def _text(value: str, field: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > _MAX_TEXT:
        raise ValidationError(f"{field} must be non-empty text of at most {_MAX_TEXT} characters")
    return value.strip()


def _digest(value: Any) -> str:
    try:
        encoded = json.dumps(value, ensure_ascii=False, sort_keys=True,
                             separators=(",", ":"), allow_nan=False).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise ValidationError("evidence must be finite JSON data") from exc
    return hashlib.sha256(encoded).hexdigest()


@dataclass(frozen=True, slots=True)
class QualityAssessment:
    assessment_id: str
    project_id: str
    lifecycle_stage: str
    artifact_ref: str
    artifact_digest: str
    assessor_id: str
    created_at: str
    lifecycle_stage_id: str | None = None


@dataclass(frozen=True, slots=True)
class QualityFinding:
    finding_id: str
    assessment_id: str
    severity: str
    category: str
    description: str
    evidence_ref: str
    status: str
    created_at: str


@dataclass(frozen=True, slots=True)
class ImprovementProposal:
    proposal_id: str
    project_id: str
    hypothesis: str
    expected_measure: str
    baseline: str
    proposed_change: str
    status: str
    author_id: str
    created_at: str


@dataclass(frozen=True, slots=True)
class GateAssessment:
    project_id: str
    gate: str
    status: str
    blocking_findings: int
    open_findings: int
    assessed_at: str


class QualityDirectorStore:
    """Append-only QCID evidence store in SCC's canonical SQLite database."""

    SCHEMA_VERSION = 2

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
                CREATE TABLE IF NOT EXISTS qcid_meta (
                    key TEXT PRIMARY KEY, value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS qcid_assessments (
                    assessment_id TEXT PRIMARY KEY,
                    project_id TEXT NOT NULL REFERENCES projects(project_id),
                    lifecycle_stage TEXT NOT NULL,
                    lifecycle_stage_id TEXT,
                    artifact_ref TEXT NOT NULL,
                    artifact_digest TEXT NOT NULL,
                    assessor_id TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_qcid_assessments_project
                    ON qcid_assessments(project_id, created_at);
                CREATE TABLE IF NOT EXISTS qcid_findings (
                    finding_id TEXT PRIMARY KEY,
                    assessment_id TEXT NOT NULL REFERENCES qcid_assessments(assessment_id),
                    severity TEXT NOT NULL CHECK(severity IN ('INFO','LOW','MEDIUM','HIGH','CRITICAL')),
                    category TEXT NOT NULL,
                    description TEXT NOT NULL,
                    evidence_ref TEXT NOT NULL,
                    status TEXT NOT NULL CHECK(status IN ('OPEN','MITIGATED','ACCEPTED_RISK')),
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_qcid_findings_assessment
                    ON qcid_findings(assessment_id, severity, status);
                CREATE TABLE IF NOT EXISTS qcid_verifications (
                    verification_id TEXT PRIMARY KEY,
                    assessment_id TEXT NOT NULL REFERENCES qcid_assessments(assessment_id),
                    verifier_id TEXT NOT NULL,
                    artifact_digest TEXT NOT NULL,
                    result TEXT NOT NULL CHECK(result IN ('PASS','FAIL')),
                    rationale TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    UNIQUE(assessment_id, verifier_id)
                );
                CREATE TABLE IF NOT EXISTS qcid_mitigation_verifications (
                    verification_id TEXT PRIMARY KEY,
                    finding_id TEXT NOT NULL REFERENCES qcid_findings(finding_id),
                    verifier_id TEXT NOT NULL,
                    evidence_ref TEXT NOT NULL,
                    evidence_digest TEXT NOT NULL,
                    result TEXT NOT NULL CHECK(result IN ('PASS','FAIL')),
                    rationale TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_qcid_mitigation_verifications
                    ON qcid_mitigation_verifications(finding_id, evidence_ref, evidence_digest);
                CREATE TRIGGER IF NOT EXISTS qcid_mitigation_verifications_no_update
                BEFORE UPDATE ON qcid_mitigation_verifications BEGIN
                    SELECT RAISE(ABORT, 'QCID mitigation verification is append-only');
                END;
                CREATE TRIGGER IF NOT EXISTS qcid_mitigation_verifications_no_delete
                BEFORE DELETE ON qcid_mitigation_verifications BEGIN
                    SELECT RAISE(ABORT, 'QCID mitigation verification is append-only');
                END;
                CREATE TABLE IF NOT EXISTS qcid_finding_dispositions (
                    disposition_id TEXT PRIMARY KEY,
                    finding_id TEXT NOT NULL REFERENCES qcid_findings(finding_id),
                    verifier_id TEXT NOT NULL,
                    status TEXT NOT NULL CHECK(status IN ('MITIGATED')),
                    mitigation_evidence_ref TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_qcid_finding_dispositions
                    ON qcid_finding_dispositions(finding_id, created_at);
                CREATE TABLE IF NOT EXISTS qcid_improvements (
                    proposal_id TEXT PRIMARY KEY,
                    project_id TEXT NOT NULL REFERENCES projects(project_id),
                    hypothesis TEXT NOT NULL,
                    expected_measure TEXT NOT NULL,
                    baseline TEXT NOT NULL,
                    proposed_change TEXT NOT NULL,
                    status TEXT NOT NULL CHECK(status IN ('PROPOSED','AUTHORIZED','REJECTED','VERIFIED','ROLLED_BACK')),
                    author_id TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TRIGGER IF NOT EXISTS qcid_assessments_no_update
                BEFORE UPDATE ON qcid_assessments BEGIN
                    SELECT RAISE(ABORT, 'QCID evidence is append-only');
                END;
                CREATE TRIGGER IF NOT EXISTS qcid_assessments_no_delete
                BEFORE DELETE ON qcid_assessments BEGIN
                    SELECT RAISE(ABORT, 'QCID evidence is append-only');
                END;
                CREATE TRIGGER IF NOT EXISTS qcid_findings_no_update
                BEFORE UPDATE ON qcid_findings BEGIN
                    SELECT RAISE(ABORT, 'QCID findings are append-only');
                END;
                CREATE TRIGGER IF NOT EXISTS qcid_findings_no_delete
                BEFORE DELETE ON qcid_findings BEGIN
                    SELECT RAISE(ABORT, 'QCID findings are append-only');
                END;
                CREATE TRIGGER IF NOT EXISTS qcid_verifications_no_update
                BEFORE UPDATE ON qcid_verifications BEGIN
                    SELECT RAISE(ABORT, 'QCID verifications are append-only');
                END;
                CREATE TRIGGER IF NOT EXISTS qcid_verifications_no_delete
                BEFORE DELETE ON qcid_verifications BEGIN
                    SELECT RAISE(ABORT, 'QCID verifications are append-only');
                END;
                CREATE TRIGGER IF NOT EXISTS qcid_finding_dispositions_no_update
                BEFORE UPDATE ON qcid_finding_dispositions BEGIN
                    SELECT RAISE(ABORT, 'QCID dispositions are append-only');
                END;
                CREATE TRIGGER IF NOT EXISTS qcid_finding_dispositions_no_delete
                BEFORE DELETE ON qcid_finding_dispositions BEGIN
                    SELECT RAISE(ABORT, 'QCID dispositions are append-only');
                END;
                CREATE TRIGGER IF NOT EXISTS qcid_improvements_no_update
                BEFORE UPDATE ON qcid_improvements BEGIN
                    SELECT RAISE(ABORT, 'QCID proposals are append-only');
                END;
                CREATE TRIGGER IF NOT EXISTS qcid_improvements_no_delete
                BEFORE DELETE ON qcid_improvements BEGIN
                    SELECT RAISE(ABORT, 'QCID proposals are append-only');
                END;
            """)
            # Serialize schema inspection and migration. Without this transaction,
            # concurrent SCC processes can both observe the v1 shape and race on
            # ALTER TABLE, or leave a partially upgraded schema on failure.
            conn.execute("BEGIN IMMEDIATE")
            try:
                columns = {
                    row["name"]
                    for row in conn.execute("PRAGMA table_info(qcid_assessments)")
                }
                if "lifecycle_stage_id" not in columns:
                    conn.execute(
                        "ALTER TABLE qcid_assessments ADD COLUMN lifecycle_stage_id TEXT"
                    )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS "
                    "idx_qcid_assessments_project_stage_id "
                    "ON qcid_assessments(project_id, lifecycle_stage_id)"
                )
                conn.execute(
                    "INSERT OR IGNORE INTO qcid_meta(key,value) VALUES('schema_version',?)",
                    (str(self.SCHEMA_VERSION),),
                )
                version = int(conn.execute(
                    "SELECT value FROM qcid_meta WHERE key='schema_version'"
                ).fetchone()["value"])
                if version == 1:
                    conn.execute(
                        "UPDATE qcid_meta SET value=? WHERE key='schema_version'",
                        (str(self.SCHEMA_VERSION),),
                    )
                    version = self.SCHEMA_VERSION
                if version != self.SCHEMA_VERSION:
                    raise RuntimeError(f"Unsupported QCID schema {version}")
                conn.commit()
            except Exception:
                conn.rollback()
                raise

    def record_assessment(self, *, project_id: str, lifecycle_stage: str,
                          artifact_ref: str, evidence: Any, assessor_id: str,
                          lifecycle_stage_id: str | None = None) -> QualityAssessment:
        stage = _text(lifecycle_stage, "lifecycle_stage")
        canonical_stage_id = (require_lifecycle_stage_id(lifecycle_stage_id)
                              if lifecycle_stage_id is not None else None)
        ref = _text(artifact_ref, "artifact_ref")
        assessor = _text(assessor_id, "assessor_id")
        digest = _digest(evidence)
        item = QualityAssessment(new_id("qca"), project_id, stage, ref, digest,
                                 assessor, utc_now(), canonical_stage_id)
        with closing(self._connect()) as conn:
            if not conn.execute("SELECT 1 FROM projects WHERE project_id=?", (project_id,)).fetchone():
                raise NotFoundError("Project not found")
            conn.execute("""INSERT INTO qcid_assessments
                (assessment_id,project_id,lifecycle_stage,lifecycle_stage_id,artifact_ref,
                 artifact_digest,assessor_id,created_at) VALUES(?,?,?,?,?,?,?,?)""",
                         (item.assessment_id, item.project_id, item.lifecycle_stage,
                          item.lifecycle_stage_id, item.artifact_ref, item.artifact_digest,
                          item.assessor_id, item.created_at))
        return item

    def add_finding(self, *, assessment_id: str, severity: str, category: str,
                    description: str, evidence_ref: str) -> QualityFinding:
        severity = _text(severity, "severity").upper()
        if severity not in _SEVERITIES:
            raise ValidationError("Unsupported finding severity")
        item = QualityFinding(new_id("qcf"), assessment_id, severity,
                              _text(category, "category"),
                              _text(description, "description"),
                              _text(evidence_ref, "evidence_ref"), "OPEN", utc_now())
        with closing(self._connect()) as conn:
            if not conn.execute("SELECT 1 FROM qcid_assessments WHERE assessment_id=?",
                                (assessment_id,)).fetchone():
                raise NotFoundError("Assessment not found")
            conn.execute("INSERT INTO qcid_findings VALUES(?,?,?,?,?,?,?,?)",
                         (item.finding_id, item.assessment_id, item.severity,
                          item.category, item.description, item.evidence_ref,
                          item.status, item.created_at))
        return item

    def record_independent_verification(self, *, assessment_id: str,
                                        verifier_id: str, artifact_digest: str,
                                        result: str, rationale: str) -> str:
        verifier = _text(verifier_id, "verifier_id")
        result = _text(result, "result").upper()
        if result not in {"PASS", "FAIL"}:
            raise ValidationError("result must be PASS or FAIL")
        digest = _text(artifact_digest, "artifact_digest")
        rationale = _text(rationale, "rationale")
        with closing(self._connect()) as conn:
            assessment = conn.execute(
                "SELECT assessor_id,artifact_digest FROM qcid_assessments WHERE assessment_id=?",
                (assessment_id,),
            ).fetchone()
            if assessment is None:
                raise NotFoundError("Assessment not found")
            if verifier == assessment["assessor_id"]:
                raise ValidationError("Independent verifier must differ from assessor")
            if digest != assessment["artifact_digest"]:
                raise ConflictError("Verification digest does not match assessed artifact")
            verification_id = new_id("qcv")
            try:
                conn.execute("INSERT INTO qcid_verifications VALUES(?,?,?,?,?,?,?)",
                             (verification_id, assessment_id, verifier, digest,
                              result, rationale, utc_now()))
            except sqlite3.IntegrityError as exc:
                raise ConflictError("Verifier has already verified this assessment") from exc
        return verification_id

    def record_mitigation_verification(
        self, *, finding_id: str, verifier_id: str, evidence_ref: str,
        evidence: Any, result: str, rationale: str,
    ) -> str:
        """Append an independent review of the exact mitigation evidence bytes/data."""
        verifier = _text(verifier_id, "verifier_id")
        ref = _text(evidence_ref, "evidence_ref")
        outcome = _text(result, "result").upper()
        if outcome not in {"PASS", "FAIL"}:
            raise ValidationError("result must be PASS or FAIL")
        digest = _digest(evidence)
        reason = _text(rationale, "rationale")
        with closing(self._connect()) as conn:
            row = conn.execute("""
                SELECT a.assessor_id FROM qcid_findings f
                JOIN qcid_assessments a ON a.assessment_id=f.assessment_id
                WHERE f.finding_id=?
            """, (finding_id,)).fetchone()
            if row is None:
                raise NotFoundError("Finding not found")
            if verifier == row["assessor_id"]:
                raise ValidationError("Mitigation verification requires an independent verifier")
            verification_id = new_id("qcmv")
            conn.execute(
                "INSERT INTO qcid_mitigation_verifications VALUES(?,?,?,?,?,?,?,?)",
                (verification_id, finding_id, verifier, ref, digest, outcome,
                 reason, utc_now()),
            )
        return verification_id

    def record_finding_mitigation(
        self, *, finding_id: str, verifier_id: str,
        mitigation_evidence_ref: str, mitigation_evidence: Any,
    ) -> str:
        """Record mitigation only after PASS for this exact evidence by its reviewer."""
        verifier = _text(verifier_id, "verifier_id")
        evidence_ref = _text(mitigation_evidence_ref, "mitigation_evidence_ref")
        digest = _digest(mitigation_evidence)
        with closing(self._connect()) as conn:
            row = conn.execute("""
                SELECT a.assessor_id FROM qcid_findings f
                JOIN qcid_assessments a ON a.assessment_id=f.assessment_id
                WHERE f.finding_id=?
            """, (finding_id,)).fetchone()
            if row is None:
                raise NotFoundError("Finding not found")
            if verifier == row["assessor_id"]:
                raise ValidationError("Finding mitigation requires an independent verifier")
            verification = conn.execute("""
                SELECT result FROM qcid_mitigation_verifications
                WHERE finding_id=? AND verifier_id=? AND evidence_ref=? AND evidence_digest=?
                ORDER BY created_at DESC, rowid DESC LIMIT 1
            """, (finding_id, verifier, evidence_ref, digest)).fetchone()
            if verification is None or verification["result"] != "PASS":
                raise ValidationError(
                    "Finding mitigation requires a recorded PASS for the exact mitigation evidence"
                )
            disposition_id = new_id("qcd")
            conn.execute("INSERT INTO qcid_finding_dispositions VALUES(?,?,?,?,?,?)",
                         (disposition_id, finding_id, verifier, "MITIGATED",
                          evidence_ref, utc_now()))
        return disposition_id

    def propose_improvement(self, *, project_id: str, hypothesis: str,
                            expected_measure: str, baseline: str,
                            proposed_change: str, author_id: str) -> ImprovementProposal:
        item = ImprovementProposal(
            new_id("qci"), project_id, _text(hypothesis, "hypothesis"),
            _text(expected_measure, "expected_measure"), _text(baseline, "baseline"),
            _text(proposed_change, "proposed_change"), "PROPOSED",
            _text(author_id, "author_id"), utc_now())
        with closing(self._connect()) as conn:
            if not conn.execute("SELECT 1 FROM projects WHERE project_id=?", (project_id,)).fetchone():
                raise NotFoundError("Project not found")
            conn.execute("INSERT INTO qcid_improvements VALUES(?,?,?,?,?,?,?,?,?)",
                         (item.proposal_id, item.project_id, item.hypothesis,
                          item.expected_measure, item.baseline, item.proposed_change,
                          item.status, item.author_id, item.created_at))
        return item

    def assess_gate(self, *, project_id: str, gate: str) -> GateAssessment:
        gate_name = _text(gate, "gate")
        stage_column = "lifecycle_stage_id" if gate_name in LIFECYCLE_STAGE_IDS else "lifecycle_stage"
        with closing(self._connect()) as conn:
            if not conn.execute("SELECT 1 FROM projects WHERE project_id=?", (project_id,)).fetchone():
                raise NotFoundError("Project not found")
            assessments = conn.execute(f"""
                SELECT assessment_id FROM qcid_assessments
                WHERE project_id=? AND {stage_column}=?
            """, (project_id, gate_name)).fetchall()
            rows = conn.execute(f"""
                SELECT f.severity,
                       COALESCE((
                           SELECT d.status FROM qcid_finding_dispositions d
                           WHERE d.finding_id=f.finding_id
                           ORDER BY d.created_at DESC LIMIT 1
                       ), f.status) AS effective_status
                FROM qcid_findings f
                JOIN qcid_assessments a ON a.assessment_id=f.assessment_id
                WHERE a.project_id=? AND a.{stage_column}=?
            """, (project_id, gate_name)).fetchall()
            open_count = sum(1 for row in rows if row["effective_status"] == "OPEN")
            blocking = sum(1 for row in rows
                           if row["effective_status"] == "OPEN"
                           and row["severity"] in {"HIGH", "CRITICAL"})
            verification_rows = conn.execute(f"""
                SELECT v.assessment_id, v.result
                FROM qcid_verifications v
                JOIN qcid_assessments a ON a.assessment_id=v.assessment_id
                WHERE a.project_id=? AND a.{stage_column}=?
            """, (project_id, gate_name)).fetchall()
            verification_by_assessment: dict[str, list[str]] = {}
            for row in verification_rows:
                verification_by_assessment.setdefault(row["assessment_id"], []).append(
                    row["result"]
                )
            results = [
                verification_by_assessment.get(row["assessment_id"], [])
                for row in assessments
            ]
            # A FAIL from any independent reviewer is authoritative. Never let
            # an unordered row overwrite it with a later PASS in a dict.
            has_failure = any("FAIL" in assessment_results for assessment_results in results)
            all_independently_verified = bool(results) and all(
                "PASS" in assessment_results and "FAIL" not in assessment_results
                for assessment_results in results
            )
            if blocking or has_failure:
                status = "BLOCKED_RECOMMENDATION"
            elif not all_independently_verified:
                status = "REVIEW_REQUIRED"
            else:
                status = "QUALITY_EVIDENCE_PASS"
        return GateAssessment(project_id, gate_name, status, blocking,
                              open_count, utc_now())
