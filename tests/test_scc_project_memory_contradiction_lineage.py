from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from scc_core.project_memory import ProjectMemoryStore
from scc_core.project_memory_candidates import ProjectMemoryCandidateStore
from scc_core.project_memory_contradiction_evidence import (
    ProjectMemoryContradictionEvidenceStore,
)
from scc_core.project_memory_contradiction_lineage import (
    ProjectMemoryContradictionLineageStore,
)
from scc_core.project_memory_contradiction_review import (
    ProjectMemoryContradictionReviewQueue,
)
from scc_core.project_memory_ingestion import ProjectMemoryIngestionService
from scc_core.project_memory_sources import ProjectMemorySourceStore
from scc_core.store import SQLiteStore


class ProjectMemoryContradictionLineageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.database = Path(self.temp.name) / "scc.sqlite3"
        self.core = SQLiteStore(self.database)
        self.project = self.core.create_project("Lineage project")
        self.memory = ProjectMemoryStore(self.database)
        self.sources = ProjectMemorySourceStore(self.database)
        self.candidates = ProjectMemoryCandidateStore(self.database)
        self.ingestion = ProjectMemoryIngestionService(
            self.sources, self.candidates,
        )
        # Evidence storage depends on the review-case table. Initialize its
        # owning queue before constructing the evidence registry.
        self.queue = ProjectMemoryContradictionReviewQueue(self.database)
        self.evidence_store = ProjectMemoryContradictionEvidenceStore(self.database)
        self.lineage = ProjectMemoryContradictionLineageStore(self.database)

    def tearDown(self):
        self.temp.cleanup()

    def test_candidate_evidence_resolves_to_immutable_ingestion_receipt(self):
        result = self.ingestion.ingest_text_document(
            project_id=self.project.project_id,
            source_ref="docs/architecture.md", title="Architecture",
            content="El sistema utiliza SQLite local.",
            media_type="text/markdown",
        )
        candidate = result.candidates[0]
        case = self.queue.create_case(
            project_id=self.project.project_id,
            left_content=candidate.content,
            right_content="El sistema no utiliza SQLite local.",
            left_category=candidate.category, right_category="FACT",
            left_source_ref="docs/architecture.md",
            right_source_ref="manual:deployment",
        )
        evidence, created = self.evidence_store.record_evidence(
            project_id=self.project.project_id, case_id=case.case_id,
            side="LEFT", provenance_status="DOCUMENT_RANGE_RESOLVED",
            source_id=result.source.source_id, source_ref=result.source.source_ref,
            content_digest=result.content_digest, media_type=result.source.media_type,
            coordinate_space="document_text_chars", start_offset=0,
            end_offset=len(candidate.content), evidence_text=candidate.content,
        )
        self.assertTrue(created)

        lineage, lineage_created = self.lineage.record_candidate_lineage(
            project_id=self.project.project_id, evidence_id=evidence.evidence_id,
            candidate_id=candidate.candidate_id,
        )
        self.assertTrue(lineage_created)
        self.assertEqual(lineage.record_type, "CANDIDATE")
        self.assertEqual(lineage.record_id, candidate.candidate_id)
        self.assertEqual(lineage.ingestion_id, result.ingestion_id)
        self.assertTrue(lineage.pipeline_version.startswith("paragraph-structured-v2"))
        self.assertEqual(lineage.extractor_version, "rule-extractor-v1")
        self.assertEqual(lineage.rule_id, "fallback-unclassified-v1")

        replay, replay_created = self.lineage.record_candidate_lineage(
            project_id=self.project.project_id, evidence_id=evidence.evidence_id,
            candidate_id=candidate.candidate_id,
        )
        self.assertFalse(replay_created)
        self.assertEqual(replay.lineage_id, lineage.lineage_id)

    def test_accepted_memory_contradiction_links_to_candidate_acceptance(self):
        result = self.ingestion.ingest_text_document(
            project_id=self.project.project_id,
            source_ref="docs/accepted.md", title="Accepted source",
            content="El proyecto prioriza accesibilidad peatonal.",
            media_type="text/markdown",
        )
        candidate = result.candidates[0]
        accepted_memory = self.candidates.accept(
            project_id=self.project.project_id,
            candidate_id=candidate.candidate_id,
            review_note="Verificado por revisión humana.",
        )
        case = self.queue.create_case(
            project_id=self.project.project_id,
            left_content=accepted_memory.content,
            right_content="El proyecto no prioriza accesibilidad peatonal.",
            left_category=accepted_memory.category,
            right_category="FACT",
            left_source_ref="docs/accepted.md",
            right_source_ref="manual:counterstatement",
        )
        evidence, _ = self.evidence_store.record_evidence(
            project_id=self.project.project_id, case_id=case.case_id,
            side="LEFT", provenance_status="SOURCE_REVISION_ONLY",
            source_id=result.source.source_id,
            source_ref=result.source.source_ref,
            content_digest=result.content_digest,
            media_type=result.source.media_type,
        )
        lineage, created = self.lineage.record_memory_acceptance_lineage(
            project_id=self.project.project_id,
            evidence_id=evidence.evidence_id,
            memory_id=accepted_memory.memory_id,
        )
        self.assertTrue(created)
        self.assertEqual(lineage.memory_id, accepted_memory.memory_id)
        self.assertEqual(lineage.candidate_id, candidate.candidate_id)
        self.assertEqual(lineage.source_id, result.source.source_id)
        self.assertEqual(lineage.source_digest, result.content_digest)

        replay, replay_created = self.lineage.record_memory_acceptance_lineage(
            project_id=self.project.project_id,
            evidence_id=evidence.evidence_id,
            memory_id=accepted_memory.memory_id,
        )
        self.assertFalse(replay_created)
        self.assertEqual(replay.lineage_id, lineage.lineage_id)

    def test_acceptance_lineage_rejects_evidence_from_different_source_revision(self):
        result = self.ingestion.ingest_text_document(
            project_id=self.project.project_id,
            source_ref="docs/accepted.md", title="Accepted source",
            content="El proyecto prioriza accesibilidad peatonal.",
            media_type="text/markdown",
        )
        candidate = result.candidates[0]
        accepted_memory = self.candidates.accept(
            project_id=self.project.project_id,
            candidate_id=candidate.candidate_id,
        )
        other_source = self.sources.register_source(
            project_id=self.project.project_id, source_type="DOCUMENT",
            source_ref="docs/other.md", title="Other source",
            content_digest="b" * 64, media_type="text/markdown",
        )
        case = self.queue.create_case(
            project_id=self.project.project_id,
            left_content=accepted_memory.content,
            right_content="Contrary statement.",
            left_category=accepted_memory.category, right_category="FACT",
            left_source_ref="docs/other.md", right_source_ref="manual:other",
        )
        evidence, _ = self.evidence_store.record_evidence(
            project_id=self.project.project_id, case_id=case.case_id,
            side="LEFT", provenance_status="SOURCE_REVISION_ONLY",
            source_id=other_source.source_id, source_ref=other_source.source_ref,
            content_digest=other_source.content_digest,
            media_type=other_source.media_type,
        )
        from scc_core.errors import ConflictError
        with self.assertRaises(ConflictError):
            self.lineage.record_memory_acceptance_lineage(
                project_id=self.project.project_id,
                evidence_id=evidence.evidence_id,
                memory_id=accepted_memory.memory_id,
            )

    def test_lineage_rejects_candidate_without_ingestion_receipt(self):
        source = self.sources.register_source(
            project_id=self.project.project_id, source_type="DOCUMENT",
            source_ref="manual.md", title="Manual",
            content_digest="a" * 64, media_type="text/markdown",
        )
        candidate = self.candidates.propose(
            project_id=self.project.project_id, source_id=source.source_id,
            category="FACT", content="Afirmación manual.",
        )
        case = self.queue.create_case(
            project_id=self.project.project_id,
            left_content=candidate.content, right_content="Otra afirmación.",
            left_category="FACT", right_category="FACT",
            left_source_ref="manual.md", right_source_ref="other.md",
        )
        evidence, _ = self.evidence_store.record_evidence(
            project_id=self.project.project_id, case_id=case.case_id,
            side="LEFT", provenance_status="SOURCE_REVISION_ONLY",
            source_id=source.source_id, source_ref=source.source_ref,
            content_digest=source.content_digest, media_type=source.media_type,
        )
        from scc_core.errors import NotFoundError
        with self.assertRaises(NotFoundError):
            self.lineage.record_candidate_lineage(
                project_id=self.project.project_id, evidence_id=evidence.evidence_id,
                candidate_id=candidate.candidate_id,
            )


if __name__ == "__main__":
    unittest.main()
