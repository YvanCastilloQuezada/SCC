from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from scc_core.errors import NotFoundError
from scc_core.project_memory import ProjectMemoryStore
from scc_core.project_memory_candidates import ProjectMemoryCandidateStore
from scc_core.project_memory_contradiction_dossier import (
    ProjectMemoryContradictionDossier,
)
from scc_core.project_memory_contradiction_evidence import (
    ProjectMemoryContradictionEvidenceStore,
)
from scc_core.project_memory_contradiction_review import (
    ProjectMemoryContradictionReviewQueue,
)
from scc_core.project_memory_contradiction_staging import (
    ProjectMemoryContradictionStager,
)
from scc_core.project_memory_ingestion import ProjectMemoryIngestionService
from scc_core.project_memory_sources import ProjectMemorySourceStore
from scc_core.store import SQLiteStore


class ProjectMemoryContradictionDossierTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.database = Path(self.temp.name) / "scc.sqlite3"
        self.core = SQLiteStore(self.database)
        self.project = self.core.create_project("Dossier project")
        self.other = self.core.create_project("Other dossier project")
        self.memory = ProjectMemoryStore(self.database)
        self.sources = ProjectMemorySourceStore(self.database)
        self.candidates = ProjectMemoryCandidateStore(self.database)
        self.ingestion = ProjectMemoryIngestionService(self.sources, self.candidates)
        self.stager = ProjectMemoryContradictionStager(str(self.database))
        self.dossiers = ProjectMemoryContradictionDossier(self.database)

    def tearDown(self):
        self.temp.cleanup()

    def test_reconstructs_candidate_ingestion_and_accepted_memory_review(self):
        accepted_text = "Dato: El sistema utiliza SQLite local."
        contrary_text = "Dato: El sistema no utiliza SQLite local."
        accepted_result = self.ingestion.ingest_text_document(
            project_id=self.project.project_id, source_ref="accepted.md",
            title="Accepted source", content=accepted_text,
            media_type="text/markdown",
        )
        contrary_result = self.ingestion.ingest_text_document(
            project_id=self.project.project_id, source_ref="contrary.md",
            title="Contrary source", content=contrary_text,
            media_type="text/markdown",
        )
        accepted_candidate = accepted_result.candidates[0]
        accepted_memory = self.candidates.accept(
            project_id=self.project.project_id,
            candidate_id=accepted_candidate.candidate_id,
            review_note="Aceptado tras cotejo documental.",
        )
        contrary_candidate = contrary_result.candidates[0]

        staged = self.stager.stage_project(project_id=self.project.project_id)
        self.assertEqual(staged.findings_count, 1)
        case_id = staged.case_ids[0]
        dossier = self.dossiers.get_dossier(
            project_id=self.project.project_id, case_id=case_id,
        )
        self.assertEqual(dossier.review_status, "PENDING_REVIEW")
        self.assertEqual(dossier.completeness, "RESOLVED")
        self.assertEqual(len(dossier.sides), 2)
        self.assertEqual([side["side"] for side in dossier.sides], ["LEFT", "RIGHT"])
        self.assertEqual([event["event_type"] for event in dossier.review_events], ["PENDING_REVIEW"])
        timeline_types = [event["event_type"] for event in dossier.timeline]
        self.assertIn("CANDIDATE_RECORDED", timeline_types)
        self.assertIn("INGESTION_COMPLETED", timeline_types)
        self.assertIn("MEMORY_ACCEPTED", timeline_types)
        self.assertEqual(timeline_types[-1], "PENDING_REVIEW")
        timeline_times = [event["occurred_at"] for event in dossier.timeline]
        self.assertEqual(timeline_times, sorted(timeline_times))

        memory_side = next(
            side for side in dossier.sides
            if side["statement"] == accepted_memory.content
        )
        candidate_side = next(
            side for side in dossier.sides
            if side["statement"] == contrary_candidate.content
        )
        self.assertEqual(memory_side["source_revision_status"], "RESOLVED")
        self.assertEqual(memory_side["acceptance_status"], "RESOLVED")
        self.assertEqual(
            memory_side["acceptance"]["candidate_id"],
            accepted_candidate.candidate_id,
        )
        self.assertEqual(
            memory_side["acceptance"]["human_decision"]["review_note"],
            "Aceptado tras cotejo documental.",
        )
        self.assertEqual(candidate_side["candidate_status"], "RESOLVED")
        self.assertEqual(candidate_side["ingestion_status"], "RESOLVED")

    def test_reconstructs_final_human_contradiction_review_event(self):
        left = "Dato: La política exige revisión humana."
        right = "Dato: La política no exige revisión humana."
        self.ingestion.ingest_text_document(
            project_id=self.project.project_id, source_ref="left.md",
            title="Left", content=left, media_type="text/markdown",
        )
        self.ingestion.ingest_text_document(
            project_id=self.project.project_id, source_ref="right.md",
            title="Right", content=right, media_type="text/markdown",
        )
        staged = self.stager.stage_project(project_id=self.project.project_id)
        case_id = staged.case_ids[0]

        queue = ProjectMemoryContradictionReviewQueue(self.database)
        queue.review_case(
            project_id=self.project.project_id, case_id=case_id,
            expected="CONFLICT", reviewer="reviewer-01",
            annotation_rationale="Las proposiciones tienen polaridad opuesta.",
        )
        dossier = self.dossiers.get_dossier(
            project_id=self.project.project_id, case_id=case_id,
        )
        self.assertEqual(dossier.review_status, "REVIEWED")
        self.assertEqual(dossier.review_events[-1]["expected_label"], "CONFLICT")
        self.assertEqual(
            dossier.review_events[-1]["annotation_rationale"],
            "Las proposiciones tienen polaridad opuesta.",
        )


    def test_legacy_manual_memory_without_acceptance_lineage_is_not_repaired(self):
        memory_text = "Dato: El sistema conserva registros locales."
        contrary_text = "Dato: El sistema no conserva registros locales."
        source = self.sources.register_source(
            project_id=self.project.project_id, source_type="DOCUMENT",
            source_ref="legacy-memory.md", title="Legacy memory source",
            content_digest="a" * 64, media_type="text/markdown",
        )
        legacy_memory = self.memory.add_memory(
            project_id=self.project.project_id, category="FACT",
            content=memory_text, source_type="DOCUMENT",
            source_ref=source.source_ref, source_digest=source.content_digest,
        )
        self.ingestion.ingest_text_document(
            project_id=self.project.project_id, source_ref="contrary-legacy.md",
            title="Contrary", content=contrary_text, media_type="text/markdown",
        )
        staged = self.stager.stage_project(project_id=self.project.project_id)
        dossier = self.dossiers.get_dossier(
            project_id=self.project.project_id, case_id=staged.case_ids[0],
        )
        memory_side = next(
            side for side in dossier.sides
            if side["statement"] == legacy_memory.content
        )
        self.assertEqual(memory_side["source_revision_status"], "RESOLVED")
        self.assertEqual(memory_side["candidate_status"], "MISSING")
        self.assertEqual(memory_side["acceptance_status"], "MISSING")
        self.assertEqual(dossier.completeness, "PARTIAL")

    def test_source_digest_mismatch_is_reported_not_inferred_away(self):
        source = self.sources.register_source(
            project_id=self.project.project_id, source_type="DOCUMENT",
            source_ref="digest-source.md", title="Digest source",
            content_digest="b" * 64, media_type="text/markdown",
        )
        queue = ProjectMemoryContradictionReviewQueue(self.database)
        case = queue.create_case(
            project_id=self.project.project_id,
            left_content="Dato: El archivo contiene una regla explícita.",
            right_content="Dato: El archivo no contiene una regla explícita.",
            left_category="FACT", right_category="FACT",
            left_source_ref=source.source_ref, right_source_ref="legacy:unknown",
        )
        evidence_store = ProjectMemoryContradictionEvidenceStore(self.database)
        evidence_store.record_evidence(
            project_id=self.project.project_id, case_id=case.case_id,
            side="LEFT", provenance_status="SOURCE_REVISION_ONLY",
            source_id=source.source_id, source_ref=source.source_ref,
            content_digest="c" * 64, media_type=source.media_type,
        )
        dossier = self.dossiers.get_dossier(
            project_id=self.project.project_id, case_id=case.case_id,
        )
        left_side = dossier.sides[0]
        self.assertEqual(left_side["source_revision_status"], "MISSING")
        self.assertEqual(left_side["source_revision_error"], "SOURCE_REVISION_MISMATCH")
        self.assertEqual(dossier.completeness, "PARTIAL")

    def test_project_scope_prevents_cross_project_case_retrieval(self):
        left = "Dato: El sistema usa almacenamiento local."
        right = "Dato: El sistema no usa almacenamiento local."
        self.ingestion.ingest_text_document(
            project_id=self.project.project_id, source_ref="scope-left.md",
            title="Scope left", content=left, media_type="text/markdown",
        )
        self.ingestion.ingest_text_document(
            project_id=self.project.project_id, source_ref="scope-right.md",
            title="Scope right", content=right, media_type="text/markdown",
        )
        staged = self.stager.stage_project(project_id=self.project.project_id)
        with self.assertRaises(NotFoundError):
            self.dossiers.get_dossier(
                project_id=self.other.project_id, case_id=staged.case_ids[0],
            )


if __name__ == "__main__":
    unittest.main()
