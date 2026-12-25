from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import hashlib
import sqlite3
import tempfile
import unittest
from pathlib import Path

from scc_core.errors import ValidationError
from scc_core.project_memory import ProjectMemoryStore
from scc_core.project_memory_candidates import ProjectMemoryCandidateStore
from scc_core.project_memory_contradiction_staging import (
    ProjectMemoryContradictionStager,
)
from scc_core.project_memory_contradiction_evidence import (
    ProjectMemoryContradictionEvidenceStore,
)
from scc_core.project_memory_contradiction_lineage import (
    ProjectMemoryContradictionLineageStore,
)
from scc_core.project_memory_ingestion import ProjectMemoryIngestionService
from scc_core.project_memory_sources import ProjectMemorySourceStore
from scc_core.store import SQLiteStore


class ProjectMemoryContradictionStagerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.database = Path(self.temp.name) / "scc.sqlite3"
        self.core = SQLiteStore(self.database)
        self.project = self.core.create_project("Staging project")
        self.other = self.core.create_project("Other project")
        self.memory = ProjectMemoryStore(self.database)
        self.sources = ProjectMemorySourceStore(self.database)
        self.candidates = ProjectMemoryCandidateStore(self.database)
        self.stager = ProjectMemoryContradictionStager(str(self.database))

    def tearDown(self):
        self.temp.cleanup()

    def register(self, ref: str):
        digest = hashlib.sha256(ref.encode("utf-8")).hexdigest()
        return self.sources.register_source(
            project_id=self.project.project_id,
            source_type="DOCUMENT",
            source_ref=ref,
            title=ref,
            content_digest=digest,
            media_type="text/markdown",
        )

    def test_detector_finding_is_staged_with_source_references_and_is_idempotent(self):
        source_a = self.register("architecture.md#memory")
        source_b = self.register("deployment.md#candidate")
        self.memory.add_memory(
            project_id=self.project.project_id,
            category="FACT",
            content="Dato: El sistema utiliza SQLite local.",
            source_type="DOCUMENT",
            source_ref=source_a.source_ref,
            source_digest=source_a.content_digest,
        )
        self.candidates.propose(
            project_id=self.project.project_id,
            source_id=source_b.source_id,
            category="FACT",
            content="Dato: El sistema no utiliza SQLite local.",
        )

        first = self.stager.stage_project(project_id=self.project.project_id)
        self.assertEqual(first.findings_count, 1)
        self.assertEqual(first.staged_count, 1)
        self.assertEqual(first.existing_count, 0)
        self.assertEqual(len(first.case_ids), 1)

        case = self.stager.review_queue.get_case(
            project_id=self.project.project_id, case_id=first.case_ids[0],
        )
        self.assertEqual(case.status, "PENDING_REVIEW")
        self.assertEqual(case.left_content, "Dato: El sistema no utiliza SQLite local.")
        self.assertEqual(case.right_content, "Dato: El sistema utiliza SQLite local.")
        self.assertIn("deployment.md#candidate::scc-candidate:", case.left_source_ref)
        self.assertEqual(case.right_source_ref, "architecture.md#memory")
        self.assertIsNone(case.expected)

        second = self.stager.stage_project(project_id=self.project.project_id)
        self.assertEqual(second.findings_count, 1)
        self.assertEqual(second.staged_count, 0)
        self.assertEqual(second.existing_count, 1)
        self.assertEqual(second.case_ids, ())

    def test_candidate_document_offsets_are_preserved_in_source_reference(self):
        source = self.register("specification.md")
        candidate = self.candidates.propose(
            project_id=self.project.project_id,
            source_id=source.source_id,
            category="FACT",
            content="El sistema no utiliza SQLite local.",
        )
        with sqlite3.connect(self.database) as conn:
            conn.execute(
                """INSERT INTO project_memory_candidate_evidence
                   (evidence_id,project_id,candidate_id,rule_id,extractor_version,
                    coordinate_space,start_offset,end_offset,evidence_text,created_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?)""",
                ("evidence-1", self.project.project_id, candidate.candidate_id,
                 "rule-test", "extractor-test", "document_text_chars",
                 120, 120 + len(candidate.content), candidate.content, "2026-12-14T00:00:00Z"),
            )
        self.memory.add_memory(
            project_id=self.project.project_id,
            category="FACT",
            content="El sistema utiliza SQLite local.",
            source_type="MANUAL",
            source_ref="manual:deployment",
        )

        result = self.stager.stage_project(project_id=self.project.project_id)
        self.assertEqual(result.staged_count, 1)
        case = self.stager.review_queue.get_case(
            project_id=self.project.project_id, case_id=result.case_ids[0],
        )
        self.assertIn(
            f":document-chars:120-{120 + len(candidate.content)}",
            case.left_source_ref,
        )

    def test_staging_records_structured_document_evidence_for_candidate_side(self):
        source = self.register("evidence-specification.md")
        candidate_text = "El sistema no utiliza SQLite local."
        candidate = self.candidates.propose(
            project_id=self.project.project_id, source_id=source.source_id,
            category="FACT", content=candidate_text,
        )
        with sqlite3.connect(self.database) as conn:
            conn.execute(
                """INSERT INTO project_memory_candidate_evidence
                   (evidence_id,project_id,candidate_id,rule_id,extractor_version,
                    coordinate_space,start_offset,end_offset,evidence_text,created_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?)""",
                ("evidence-doc", self.project.project_id, candidate.candidate_id,
                 "rule-test", "extractor-test", "document_text_chars",
                 250, 250 + len(candidate_text), candidate_text,
                 "2026-12-14T00:00:00Z"),
            )
        self.memory.add_memory(
            project_id=self.project.project_id, category="FACT",
            content="El sistema utiliza SQLite local.", source_type="MANUAL",
            source_ref="manual:deployment",
        )

        result = self.stager.stage_project(project_id=self.project.project_id)
        case_id = result.case_ids[0]
        evidence_store = ProjectMemoryContradictionEvidenceStore(self.database)
        evidence = evidence_store.list_case_evidence(
            project_id=self.project.project_id, case_id=case_id,
        )
        left = next(item for item in evidence if item.side == "LEFT")
        right = next(item for item in evidence if item.side == "RIGHT")
        self.assertEqual(left.provenance_status, "DOCUMENT_RANGE_RESOLVED")
        self.assertEqual(left.source_id, source.source_id)
        self.assertEqual(left.content_digest, source.content_digest)
        self.assertEqual(left.coordinate_space, "document_text_chars")
        self.assertEqual(left.start_offset, 250)
        self.assertEqual(left.evidence_text, candidate_text)
        self.assertEqual(right.provenance_status, "LEGACY_UNRESOLVED")

    def test_staging_enriches_existing_legacy_case_without_duplicate(self):
        source_a = self.register("legacy-memory.md")
        source_b = self.register("legacy-candidate.md")
        memory = self.memory.add_memory(
            project_id=self.project.project_id, category="FACT",
            content="El sistema utiliza SQLite local.", source_type="DOCUMENT",
            source_ref=source_a.source_ref, source_digest=source_a.content_digest,
        )
        candidate = self.candidates.propose(
            project_id=self.project.project_id, source_id=source_b.source_id,
            category="FACT", content="El sistema no utiliza SQLite local.",
        )
        legacy_case = self.stager.review_queue.create_case(
            project_id=self.project.project_id,
            left_content=candidate.content, right_content=memory.content,
            left_category=candidate.category, right_category=memory.category,
            left_source_ref=f"{source_b.source_ref}::scc-candidate:{candidate.candidate_id}",
            right_source_ref=source_a.source_ref,
        )

        result = self.stager.stage_project(project_id=self.project.project_id)
        self.assertEqual(result.staged_count, 0)
        self.assertEqual(result.existing_count, 1)
        self.assertEqual(result.case_ids, ())
        evidence = ProjectMemoryContradictionEvidenceStore(
            self.database
        ).list_case_evidence(
            project_id=self.project.project_id, case_id=legacy_case.case_id,
        )
        self.assertEqual({item.side for item in evidence}, {"LEFT", "RIGHT"})
        self.assertEqual(
            next(item for item in evidence if item.side == "LEFT").source_id,
            source_b.source_id,
        )
        self.assertEqual(
            next(item for item in evidence if item.side == "RIGHT").source_id,
            source_a.source_id,
        )

    def test_staging_links_document_evidence_to_ingestion_receipt(self):
        ingestion = ProjectMemoryIngestionService(self.sources, self.candidates)
        document = "Dato: El sistema no utiliza SQLite local."
        result = ingestion.ingest_text_document(
            project_id=self.project.project_id,
            source_ref="docs/system-facts.md", title="System facts",
            content=document, media_type="text/markdown",
        )
        candidate = result.candidates[0]
        self.assertEqual(candidate.category, "FACT")
        self.memory.add_memory(
            project_id=self.project.project_id, category="FACT",
            content="Dato: El sistema utiliza SQLite local.", source_type="MANUAL",
            source_ref="manual:deployment",
        )

        staged = self.stager.stage_project(project_id=self.project.project_id)
        self.assertEqual(staged.staged_count, 1)
        case_id = staged.case_ids[0]
        evidence = ProjectMemoryContradictionEvidenceStore(
            self.database
        ).list_case_evidence(
            project_id=self.project.project_id, case_id=case_id,
        )
        candidate_evidence = next(
            item for item in evidence if item.side == "LEFT"
        )
        lineage = ProjectMemoryContradictionLineageStore(
            self.database
        ).list_for_evidence(
            project_id=self.project.project_id,
            evidence_id=candidate_evidence.evidence_id,
        )
        self.assertEqual(len(lineage), 1)
        self.assertEqual(lineage[0].record_id, candidate.candidate_id)
        self.assertEqual(lineage[0].ingestion_id, result.ingestion_id)
        self.assertEqual(lineage[0].pipeline_version, "paragraph-structured-v2-document-offsets-rule-extractor-v1")
        self.assertEqual(lineage[0].extractor_version, "rule-extractor-v1")
        self.assertEqual(lineage[0].rule_id, "fact-explicit-v1")

    def test_staging_links_accepted_memory_to_its_original_candidate(self):
        ingestion = ProjectMemoryIngestionService(self.sources, self.candidates)
        accepted_source = ingestion.ingest_text_document(
            project_id=self.project.project_id,
            source_ref="docs/accepted-claim.md", title="Accepted claim",
            content="Dato: El sistema utiliza SQLite local.",
            media_type="text/markdown",
        )
        accepted_candidate = accepted_source.candidates[0]
        accepted_memory = self.candidates.accept(
            project_id=self.project.project_id,
            candidate_id=accepted_candidate.candidate_id,
            review_note="Human verified.",
        )
        contrary_source = self.register("docs/contrary-claim.md")
        self.candidates.propose(
            project_id=self.project.project_id,
            source_id=contrary_source.source_id,
            category="FACT",
            content="Dato: El sistema no utiliza SQLite local.",
        )

        staged = self.stager.stage_project(project_id=self.project.project_id)
        self.assertEqual(staged.findings_count, 1)
        self.assertEqual(staged.staged_count, 1)
        case_id = staged.case_ids[0]
        evidence = ProjectMemoryContradictionEvidenceStore(
            self.database
        ).list_case_evidence(
            project_id=self.project.project_id, case_id=case_id,
        )
        memory_evidence = next(
            item for item in evidence
            if item.source_id == accepted_source.source.source_id
        )
        with sqlite3.connect(self.database) as conn:
            lineage = conn.execute(
                """SELECT candidate_id,memory_id,source_digest
                   FROM project_contradiction_memory_acceptance_lineage
                   WHERE project_id=? AND evidence_id=?""",
                (self.project.project_id, memory_evidence.evidence_id),
            ).fetchone()
        self.assertEqual(
            lineage,
            (accepted_candidate.candidate_id, accepted_memory.memory_id,
             accepted_source.content_digest),
        )

    def test_project_scope_does_not_mix_other_project_records(self):
        source = self.register("project-a.md")
        self.memory.add_memory(
            project_id=self.other.project_id,
            category="FACT",
            content="El sistema utiliza SQLite local.",
            source_type="MANUAL",
            source_ref="manual:other",
        )
        self.candidates.propose(
            project_id=self.project.project_id,
            source_id=source.source_id,
            category="FACT",
            content="El sistema no utiliza SQLite local.",
        )
        result = self.stager.stage_project(project_id=self.project.project_id)
        self.assertEqual(result.findings_count, 0)
        self.assertEqual(result.staged_count, 0)

    def test_concurrent_staging_persists_one_case(self):
        source_a = self.register("concurrent-memory.md")
        source_b = self.register("concurrent-candidate.md")
        self.memory.add_memory(
            project_id=self.project.project_id,
            category="FACT",
            content="El sistema utiliza SQLite local.",
            source_type="DOCUMENT",
            source_ref=source_a.source_ref,
            source_digest=source_a.content_digest,
        )
        self.candidates.propose(
            project_id=self.project.project_id,
            source_id=source_b.source_id,
            category="FACT",
            content="El sistema no utiliza SQLite local.",
        )
        stagers = [
            ProjectMemoryContradictionStager(str(self.database))
            for _ in range(8)
        ]

        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(
                lambda stager: stager.stage_project(project_id=self.project.project_id),
                stagers,
            ))

        self.assertEqual(sum(item.staged_count for item in results), 1)
        self.assertEqual(
            sum(item.existing_count for item in results), 7
        )
        cases = self.stager.review_queue.list_cases(
            project_id=self.project.project_id
        )
        self.assertEqual(len(cases), 1)
        self.assertEqual(cases[0].status, "PENDING_REVIEW")

    def test_invalid_project_is_rejected(self):
        with self.assertRaises(ValidationError):
            self.stager.stage_project(project_id=" ")


if __name__ == "__main__":
    unittest.main()
