from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from scc_core.errors import ConflictError, ValidationError
from scc_core.quality_director import QualityDirectorStore
from scc_core.store import SQLiteStore


class QualityDirectorStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.database = Path(self.temp.name) / "scc.sqlite3"
        self.core = SQLiteStore(self.database)
        self.project = self.core.create_project("QCID test project")
        self.qcid = QualityDirectorStore(self.database)

    def tearDown(self):
        self.temp.cleanup()

    def test_assessment_digest_and_independent_verification(self):
        evidence = {"tests": {"passed": 12, "failed": 0}, "revision": "abc123"}
        assessment = self.qcid.record_assessment(
            project_id=self.project.project_id,
            lifecycle_stage="VALIDATION",
            lifecycle_stage_id="SUPERVISION_VERIFICACION",
            artifact_ref="commit:abc123",
            evidence=evidence,
            assessor_id="builder-agent",
        )
        with self.assertRaisesRegex(ValidationError, "differ from assessor"):
            self.qcid.record_independent_verification(
                assessment_id=assessment.assessment_id,
                verifier_id="builder-agent",
                artifact_digest=assessment.artifact_digest,
                result="PASS",
                rationale="Self-review is not independent",
            )
        with self.assertRaises(ConflictError):
            self.qcid.record_independent_verification(
                assessment_id=assessment.assessment_id,
                verifier_id="quality-agent",
                artifact_digest="0" * 64,
                result="PASS",
                rationale="Wrong artifact digest",
            )
        self.qcid.record_independent_verification(
            assessment_id=assessment.assessment_id,
            verifier_id="quality-agent",
            artifact_digest=assessment.artifact_digest,
            result="PASS",
            rationale="Evidence and artifact digest independently checked",
        )
        with self.assertRaises(ConflictError):
            self.qcid.record_independent_verification(
                assessment_id=assessment.assessment_id,
                verifier_id="quality-agent",
                artifact_digest=assessment.artifact_digest,
                result="PASS",
                rationale="Duplicate verification",
            )

    def test_high_finding_blocks_gate_recommendation(self):
        assessment = self.qcid.record_assessment(
            project_id=self.project.project_id,
            lifecycle_stage="TESTING",
            artifact_ref="commit:def456",
            evidence={"tests": "incomplete"},
            assessor_id="test-agent",
        )
        self.qcid.add_finding(
            assessment_id=assessment.assessment_id,
            severity="HIGH",
            category="TEST_COVERAGE",
            description="Critical path lacks regression coverage",
            evidence_ref="test-report:coverage",
        )
        gate = self.qcid.assess_gate(
            project_id=self.project.project_id, gate="TESTING"
        )
        self.assertEqual(gate.status, "BLOCKED_RECOMMENDATION")
        self.assertEqual(gate.blocking_findings, 1)
        self.assertEqual(gate.open_findings, 1)

    def test_gate_requires_verification_even_without_findings(self):
        gate = self.qcid.assess_gate(
            project_id=self.project.project_id, gate="ARCHITECTURE"
        )
        self.assertEqual(gate.status, "REVIEW_REQUIRED")

    def test_high_finding_stops_blocking_only_after_independent_mitigation(self):
        assessment = self.qcid.record_assessment(
            project_id=self.project.project_id, lifecycle_stage="TESTING",
            artifact_ref="commit:mitigation", evidence={"tests": "initial"},
            assessor_id="builder",
        )
        finding = self.qcid.add_finding(
            assessment_id=assessment.assessment_id, severity="CRITICAL",
            category="SECURITY", description="Authorization bypass",
            evidence_ref="security-test:initial",
        )
        with self.assertRaisesRegex(ValidationError, "independent verifier"):
            self.qcid.record_finding_mitigation(
                finding_id=finding.finding_id, verifier_id="builder",
                mitigation_evidence_ref="security-test:rerun",
            )
        blocked = self.qcid.assess_gate(
            project_id=self.project.project_id, gate="TESTING"
        )
        self.assertEqual(blocked.status, "BLOCKED_RECOMMENDATION")
        mitigation_evidence = {"rerun": "passed", "tests": ["authorization-denied"]}
        with self.assertRaisesRegex(ValidationError, "exact mitigation evidence"):
            self.qcid.record_finding_mitigation(
                finding_id=finding.finding_id, verifier_id="independent-reviewer",
                mitigation_evidence_ref="security-test:rerun-passed",
                mitigation_evidence=mitigation_evidence,
            )
        self.qcid.record_mitigation_verification(
            finding_id=finding.finding_id,
            verifier_id="independent-reviewer",
            evidence_ref="security-test:rerun-passed",
            evidence=mitigation_evidence,
            result="PASS",
            rationale="Mitigation evidence independently rechecked",
        )
        with self.assertRaisesRegex(ValidationError, "exact mitigation evidence"):
            self.qcid.record_finding_mitigation(
                finding_id=finding.finding_id, verifier_id="independent-reviewer",
                mitigation_evidence_ref="security-test:rerun-passed",
                mitigation_evidence={"rerun": "passed", "tests": ["different-content"]},
            )
        self.qcid.record_finding_mitigation(
            finding_id=finding.finding_id, verifier_id="independent-reviewer",
            mitigation_evidence_ref="security-test:rerun-passed",
            mitigation_evidence=mitigation_evidence,
        )
        review_required = self.qcid.assess_gate(
            project_id=self.project.project_id, gate="TESTING"
        )
        self.assertEqual(review_required.status, "REVIEW_REQUIRED")
        with sqlite3.connect(self.database) as conn:
            with self.assertRaisesRegex(sqlite3.IntegrityError, "append-only"):
                conn.execute(
                    "DELETE FROM qcid_finding_dispositions WHERE finding_id=?",
                    (finding.finding_id,),
                )

    def test_gate_requires_every_assessment_to_pass_independent_verification(self):
        first = self.qcid.record_assessment(
            project_id=self.project.project_id, lifecycle_stage="RELEASE",
            artifact_ref="commit:one", evidence={"revision": 1},
            assessor_id="builder-one",
        )
        second = self.qcid.record_assessment(
            project_id=self.project.project_id, lifecycle_stage="RELEASE",
            artifact_ref="commit:two", evidence={"revision": 2},
            assessor_id="builder-two",
        )
        self.qcid.record_independent_verification(
            assessment_id=first.assessment_id, verifier_id="reviewer-one",
            artifact_digest=first.artifact_digest, result="PASS",
            rationale="First artifact independently checked",
        )
        gate = self.qcid.assess_gate(
            project_id=self.project.project_id, gate="RELEASE"
        )
        self.assertEqual(gate.status, "REVIEW_REQUIRED")
        self.qcid.record_independent_verification(
            assessment_id=second.assessment_id, verifier_id="reviewer-two",
            artifact_digest=second.artifact_digest, result="PASS",
            rationale="Second artifact independently checked",
        )
        gate = self.qcid.assess_gate(
            project_id=self.project.project_id, gate="RELEASE"
        )
        self.assertEqual(gate.status, "QUALITY_EVIDENCE_PASS")

    def test_any_independent_failure_blocks_gate_even_when_another_reviewer_passes(self):
        assessment = self.qcid.record_assessment(
            project_id=self.project.project_id, lifecycle_stage="RELEASE",
            artifact_ref="commit:conflicting-review", evidence={"revision": 3},
            assessor_id="builder",
        )
        self.qcid.record_independent_verification(
            assessment_id=assessment.assessment_id, verifier_id="reviewer-pass",
            artifact_digest=assessment.artifact_digest, result="PASS",
            rationale="Reviewer pass",
        )
        self.qcid.record_independent_verification(
            assessment_id=assessment.assessment_id, verifier_id="reviewer-fail",
            artifact_digest=assessment.artifact_digest, result="FAIL",
            rationale="Reviewer found unresolved defects",
        )
        gate = self.qcid.assess_gate(
            project_id=self.project.project_id, gate="RELEASE"
        )
        self.assertEqual(gate.status, "BLOCKED_RECOMMENDATION")

    def test_improvement_proposals_are_persisted_and_append_only(self):
        proposal = self.qcid.propose_improvement(
            project_id=self.project.project_id,
            hypothesis="Reducing prompt duplication lowers context use",
            expected_measure="Mean input tokens per accepted task",
            baseline="12000 tokens over 10 comparable tasks",
            proposed_change="Reuse a versioned prompt fragment",
            author_id="qcid-agent",
        )
        self.assertEqual(proposal.status, "PROPOSED")
        with sqlite3.connect(self.database) as conn:
            with self.assertRaisesRegex(sqlite3.IntegrityError, "append-only"):
                conn.execute(
                    "UPDATE qcid_improvements SET status='AUTHORIZED' WHERE proposal_id=?",
                    (proposal.proposal_id,),
                )
            with self.assertRaisesRegex(sqlite3.IntegrityError, "append-only"):
                conn.execute(
                    "DELETE FROM qcid_improvements WHERE proposal_id=?",
                    (proposal.proposal_id,),
                )

    def test_assessment_evidence_is_append_only(self):
        assessment = self.qcid.record_assessment(
            project_id=self.project.project_id,
            lifecycle_stage="DISCOVERY",
            artifact_ref="requirement:1",
            evidence={"requirements": ["R1"]},
            assessor_id="copilot",
        )
        with sqlite3.connect(self.database) as conn:
            with self.assertRaisesRegex(sqlite3.IntegrityError, "append-only"):
                conn.execute(
                    "DELETE FROM qcid_assessments WHERE assessment_id=?",
                    (assessment.assessment_id,),
                )

    def test_canonical_lifecycle_stage_is_persisted_and_assessed_without_rewriting_legacy_label(self):
        assessment = self.qcid.record_assessment(
            project_id=self.project.project_id, lifecycle_stage="legacy-quality-label",
            lifecycle_stage_id="SUPERVISION_VERIFICACION",
            artifact_ref="commit:canonical-stage", evidence={"checks": "complete"},
            assessor_id="builder",
        )
        self.assertEqual(assessment.lifecycle_stage, "legacy-quality-label")
        self.assertEqual(assessment.lifecycle_stage_id, "SUPERVISION_VERIFICACION")
        self.qcid.record_independent_verification(
            assessment_id=assessment.assessment_id, verifier_id="reviewer",
            artifact_digest=assessment.artifact_digest, result="PASS",
            rationale="Canonical stage evidence independently verified",
        )
        gate = self.qcid.assess_gate(
            project_id=self.project.project_id, gate="SUPERVISION_VERIFICACION"
        )
        self.assertEqual(gate.status, "QUALITY_EVIDENCE_PASS")

    def test_unknown_canonical_lifecycle_stage_is_rejected(self):
        with self.assertRaisesRegex(ValidationError, "nine canonical lifecycle stage IDs"):
            self.qcid.record_assessment(
                project_id=self.project.project_id, lifecycle_stage="legacy-label",
                lifecycle_stage_id="ROUTE_A_STAGE_5", artifact_ref="commit:invalid-stage",
                evidence={"checks": []}, assessor_id="builder",
            )

    def test_schema_v1_migrates_without_rewriting_existing_assessment_labels(self):
        legacy_database = Path(self.temp.name) / "legacy-scc.sqlite3"
        legacy_core = SQLiteStore(legacy_database)
        legacy_project = legacy_core.create_project("Legacy QCID project")
        with sqlite3.connect(legacy_database) as conn:
            conn.execute("CREATE TABLE qcid_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            conn.execute("INSERT INTO qcid_meta(key,value) VALUES('schema_version','1')")
            conn.execute("""
                CREATE TABLE qcid_assessments (
                    assessment_id TEXT PRIMARY KEY,
                    project_id TEXT NOT NULL REFERENCES projects(project_id),
                    lifecycle_stage TEXT NOT NULL,
                    artifact_ref TEXT NOT NULL,
                    artifact_digest TEXT NOT NULL,
                    assessor_id TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
            """)
            conn.execute(
                "INSERT INTO qcid_assessments VALUES(?,?,?,?,?,?,?)",
                ("qca_legacy", legacy_project.project_id, "DISCOVERY",
                 "requirement:legacy", "a" * 64, "legacy-assessor", "2026-01-01T00:00:00Z"),
            )
        migrated = QualityDirectorStore(legacy_database)
        with sqlite3.connect(legacy_database) as conn:
            version = conn.execute(
                "SELECT value FROM qcid_meta WHERE key='schema_version'"
            ).fetchone()[0]
            row = conn.execute(
                "SELECT lifecycle_stage,lifecycle_stage_id FROM qcid_assessments WHERE assessment_id=?",
                ("qca_legacy",),
            ).fetchone()
        self.assertEqual(version, "2")
        self.assertEqual(row, ("DISCOVERY", None))
        new_assessment = migrated.record_assessment(
            project_id=legacy_project.project_id, lifecycle_stage="legacy-label",
            lifecycle_stage_id="DEFINICION", artifact_ref="requirement:new",
            evidence={"requirements": ["R1"]}, assessor_id="new-assessor",
        )
        self.assertEqual(new_assessment.lifecycle_stage_id, "DEFINICION")


    def test_unsupported_schema_version_does_not_leave_partial_migration(self):
        legacy_database = Path(self.temp.name) / "unsupported-scc.sqlite3"
        legacy_core = SQLiteStore(legacy_database)
        legacy_core.create_project("Unsupported QCID schema project")
        with sqlite3.connect(legacy_database) as conn:
            conn.execute("CREATE TABLE qcid_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            conn.execute("INSERT INTO qcid_meta(key,value) VALUES('schema_version','99')")
            conn.execute("""CREATE TABLE qcid_assessments (
                assessment_id TEXT PRIMARY KEY,
                project_id TEXT NOT NULL REFERENCES projects(project_id),
                lifecycle_stage TEXT NOT NULL,
                artifact_ref TEXT NOT NULL,
                artifact_digest TEXT NOT NULL,
                assessor_id TEXT NOT NULL,
                created_at TEXT NOT NULL
            )""")
        with self.assertRaisesRegex(RuntimeError, "Unsupported QCID schema 99"):
            QualityDirectorStore(legacy_database)
        with sqlite3.connect(legacy_database) as conn:
            columns = {row[1] for row in conn.execute("PRAGMA table_info(qcid_assessments)")}
            version = conn.execute(
                "SELECT value FROM qcid_meta WHERE key='schema_version'"
            ).fetchone()[0]
        self.assertNotIn("lifecycle_stage_id", columns)
        self.assertEqual(version, "99")


if __name__ == "__main__":
    unittest.main()
