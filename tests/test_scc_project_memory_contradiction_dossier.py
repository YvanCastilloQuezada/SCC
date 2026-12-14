from __future__ import annotations

import hashlib
import tempfile
import unittest
from pathlib import Path

from scc_core.errors import NotFoundError
from scc_core.project_memory import ProjectMemoryStore
from scc_core.project_memory_candidates import ProjectMemoryCandidateStore
from scc_core.project_memory_contradiction_dossier import (
    ProjectMemoryContradictionDossier,
)
from scc_core.project_memory_contradiction_staging import (
    ProjectMemoryContradictionStager,
)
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
        self.stager = ProjectMemoryContradictionStager(str(self.database))
        self.dossiers = ProjectMemoryContradictionDossier(self.database)

    def tearDown(self):
        self.temp.cleanup()

    def _register(self, ref: str, content: str):
        return self.sources.register_source(
            project_id=self.project.project_id,
            source_type="DOCUMENT",
            source_ref=ref,
            title=ref,
            content_digest=hashlib.sha256(content.encode("utf-8")).hexdigest(),
            media_type="text/markdown",
        )

    def test_reconstructs_candidate_ingestion_and_accepted_memory_review(self):
        accepted_text = "Dato: El sistema utiliza SQLite local."
        contrary_text = "Dato: El sistema no utiliza SQLite local."
        accepted_source = self._register("accepted.md", accepted_text)
        contrary_source = self._register("contrary.md", contrary_text)

        accepted_candidate = self.candidates.propose(
            project_id=self.project.project_id,
            source_id=accepted_source.source_id,
            category="FACT",
            content=accepted_text,
        )
        accepted_memory = self.candidates.accept(
            project_id=self.project.project_id,
            candidate_id=accepted_candidate.candidate_id,
            review_note="Aceptado tras cotejo documental.",
        )
        contrary_candidate = self.candidates.propose(
            project_id=self.project.project_id,
            source_id=contrary_source.source_id,
            category="FACT",
            content=contrary_text,
        )

        # Manual proposals intentionally have no ingestion receipt. This test
        # verifies acceptance lineage and source revision, not fabricated ingestion.
        staged = self.stager.stage_project(project_id=self.project.project_id)
        self.assertEqual(staged.findings_count, 1)
        case_id = staged.case_ids[0]
        dossier = self.dossiers.get_dossier(
            project_id=self.project.project_id, case_id=case_id,
        )
        self.assertEqual(dossier.review_status, "PENDING_REVIEW")
        self.assertEqual(dossier.completeness, "RESOLVED")
        self.assertEqual(len(dossier.sides), 2)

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
        self.assertEqual(candidate_side["ingestion_status"], "MISSING")

    def test_reconstructs_final_human_contradiction_review_event(self):
        left = "Dato: La política exige revisión humana."
        right = "Dato: La política no exige revisión humana."
        source_left = self._register("left.md", left)
        source_right = self._register("right.md", right)
        self.candidates.propose(
            project_id=self.project.project_id, source_id=source_left.source_id,
            category="FACT", content=left,
        )
        self.candidates.propose(
            project_id=self.project.project_id, source_id=source_right.source_id,
            category="FACT", content=right,
        )
        staged = self.stager.stage_project(project_id=self.project.project_id)
        case_id = staged.case_ids[0]

        from scc_core.project_memory_contradiction_review import (
            ProjectMemoryContradictionReviewQueue,
        )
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

    def test_project_scope_prevents_cross_project_case_retrieval(self):
        left = "Dato: El sistema usa almacenamiento local."
        right = "Dato: El sistema no usa almacenamiento local."
        source_left = self._register("scope-left.md", left)
        source_right = self._register("scope-right.md", right)
        self.candidates.propose(
            project_id=self.project.project_id, source_id=source_left.source_id,
            category="FACT", content=left,
        )
        self.candidates.propose(
            project_id=self.project.project_id, source_id=source_right.source_id,
            category="FACT", content=right,
        )
        staged = self.stager.stage_project(project_id=self.project.project_id)
        with self.assertRaises(NotFoundError):
            self.dossiers.get_dossier(
                project_id=self.other.project_id, case_id=staged.case_ids[0],
            )


if __name__ == "__main__":
    unittest.main()
