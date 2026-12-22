from __future__ import annotations

import unittest

from scc_core.errors import ValidationError
from scc_core.project_memory import ProjectMemoryItem
from scc_core.project_memory_candidates import ProjectMemoryCandidate
from scc_core.project_memory_duplicates import ProjectMemoryDuplicateDetector


def candidate(candidate_id: str, content: str, *, project_id: str = "project-a",
              category: str = "FACT", status: str = "PROPOSED") -> ProjectMemoryCandidate:
    return ProjectMemoryCandidate(
        candidate_id=candidate_id, project_id=project_id, source_id="source-1",
        category=category, content=content, created_at="2026-12-14T00:00:00Z",
        status=status, reviewed_at=None, memory_id=None, review_note=None,
    )


def memory(memory_id: str, content: str, *, project_id: str = "project-a",
           category: str = "FACT", supersedes_memory_id: str | None = None) -> ProjectMemoryItem:
    return ProjectMemoryItem(
        memory_id=memory_id, project_id=project_id, category=category,
        content=content, source_type="MANUAL", source_ref="manual:test",
        source_digest=None, supersedes_memory_id=supersedes_memory_id,
        created_at="2026-12-14T00:00:00Z",
    )


class ProjectMemoryDuplicateDetectorTests(unittest.TestCase):
    def setUp(self):
        self.detector = ProjectMemoryDuplicateDetector()

    def test_exact_normalized_duplicate_ignores_case_and_whitespace(self):
        findings = self.detector.detect(
            project_id="project-a",
            candidates=[candidate("cand-1", "  El   sistema usa SQLite. ")],
            memories=[memory("mem-1", "el sistema\nusa sqlite.")],
        )
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].relation, "EXACT_NORMALIZED_DUPLICATE")
        self.assertEqual(findings[0].similarity, 1.0)
        self.assertEqual({findings[0].left_type, findings[0].right_type},
                         {"CANDIDATE", "MEMORY"})

    def test_possible_textual_duplicate_uses_jaccard_and_same_category(self):
        findings = self.detector.detect(
            project_id="project-a",
            candidates=[candidate(
                "cand-1",
                "El sistema conserva registros históricos de memoria del proyecto.",
            )],
            memories=[memory(
                "mem-1",
                "El sistema conserva registros históricos de memoria del proyecto SCC.",
            )],
        )
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].relation, "POSSIBLE_TEXTUAL_DUPLICATE")
        self.assertGreaterEqual(findings[0].similarity, 0.85)
        self.assertLess(findings[0].similarity, 1.0)

    def test_short_text_does_not_produce_possible_duplicate(self):
        findings = self.detector.detect(
            project_id="project-a",
            candidates=[candidate("cand-1", "El sistema usa SQLite local.")],
            memories=[memory("mem-1", "El sistema usa SQLite temporal.")],
        )
        self.assertEqual(findings, [])

    def test_category_mismatch_blocks_possible_overlap_but_not_exact_match(self):
        overlap = self.detector.detect(
            project_id="project-a",
            candidates=[candidate("cand-1",
                "El sistema conserva registros históricos de memoria del proyecto.",
                category="FACT")],
            memories=[memory("mem-1",
                "El sistema conserva registros históricos de memoria del proyecto SCC.",
                category="NOTE")],
        )
        self.assertEqual(overlap, [])

        exact = self.detector.detect(
            project_id="project-a",
            candidates=[candidate("cand-2", "Misma afirmación textual.", category="FACT")],
            memories=[memory("mem-2", "Misma afirmación textual.", category="NOTE")],
        )
        self.assertEqual(len(exact), 1)
        self.assertEqual(exact[0].relation, "EXACT_NORMALIZED_DUPLICATE")

    def test_rejected_candidates_superseded_memories_and_other_projects_are_excluded(self):
        findings = self.detector.detect(
            project_id="project-a",
            candidates=[
                candidate("cand-active", "Texto idéntico."),
                candidate("cand-rejected", "Texto idéntico.", status="REJECTED"),
                candidate("cand-other", "Texto idéntico.", project_id="project-b"),
            ],
            memories=[
                memory("mem-old", "Texto idéntico."),
                memory("mem-new", "Texto idéntico.", supersedes_memory_id="mem-old"),
                memory("mem-other", "Texto idéntico.", project_id="project-b"),
            ],
        )
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].right_id, "mem-new")

    def test_proposed_candidates_and_active_memories_are_compared(self):
        findings = self.detector.detect(
            project_id="project-a",
            candidates=[
                candidate("cand-1", "Afirmación duplicada en el proyecto."),
                candidate("cand-2", " Afirmación   duplicada en el proyecto. "),
            ],
            memories=[memory("mem-1", "Afirmación duplicada en el proyecto.")],
        )
        self.assertEqual(len(findings), 3)
        self.assertTrue(all(
            item.relation == "EXACT_NORMALIZED_DUPLICATE" for item in findings
        ))

    def test_threshold_and_project_id_are_validated(self):
        for threshold in (0, 1.1, True, "0.9"):
            with self.subTest(threshold=threshold), self.assertRaises(ValidationError):
                ProjectMemoryDuplicateDetector(similarity_threshold=threshold)
        with self.assertRaises(ValidationError):
            self.detector.detect(project_id=" ")

    def test_record_limit_is_enforced(self):
        records = [
            candidate(f"cand-{index}", f"Contenido distinto {index}")
            for index in range(2_001)
        ]
        with self.assertRaises(ValidationError):
            self.detector.detect(project_id="project-a", candidates=records)


if __name__ == "__main__":
    unittest.main()
