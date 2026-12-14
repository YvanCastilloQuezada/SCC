from __future__ import annotations

import unittest

from scc_core.errors import ValidationError
from scc_core.project_memory import ProjectMemoryItem
from scc_core.project_memory_candidates import ProjectMemoryCandidate
from scc_core.project_memory_contradictions import ProjectMemoryContradictionDetector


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


class ProjectMemoryContradictionDetectorTests(unittest.TestCase):
    def setUp(self):
        self.detector = ProjectMemoryContradictionDetector()

    def test_explicit_spanish_negation_is_flagged(self):
        findings = self.detector.detect(
            project_id="project-a",
            candidates=[candidate("cand-1", "El sistema no utiliza SQLite local.")],
            memories=[memory("mem-1", "El sistema utiliza SQLite local.")],
        )
        self.assertEqual(len(findings), 1)
        self.assertEqual(
            findings[0].relation, "POSSIBLE_EXPLICIT_POLARITY_CONFLICT"
        )
        self.assertEqual(findings[0].confidence, "EXPLICIT_POLARITY_ONLY")

    def test_explicit_english_negation_is_flagged(self):
        findings = self.detector.detect(
            project_id="project-a",
            candidates=[candidate("cand-1", "The service does not store user tokens.")],
            memories=[memory("mem-1", "The service store user tokens.")],
        )
        self.assertEqual(len(findings), 1)

    def test_temporal_and_conditional_statements_are_not_compared(self):
        pairs = [
            ("Actualmente el sistema no utiliza SQLite local.",
             "El sistema utiliza SQLite local."),
            ("El sistema no utiliza SQLite local antes de migración.",
             "El sistema utiliza SQLite local."),
            ("Si el usuario autoriza, el sistema no guarda tokens.",
             "El sistema guarda tokens."),
        ]
        for negative, positive in pairs:
            with self.subTest(negative=negative):
                findings = self.detector.detect(
                    project_id="project-a",
                    candidates=[candidate("cand-1", negative)],
                    memories=[memory("mem-1", positive)],
                )
                self.assertEqual(findings, [])

    def test_different_propositions_and_categories_are_not_conflicts(self):
        findings = self.detector.detect(
            project_id="project-a",
            candidates=[candidate("cand-1", "El sistema no utiliza SQLite local.")],
            memories=[memory("mem-1", "El sistema utiliza PostgreSQL remoto.")],
        )
        self.assertEqual(findings, [])

        findings = self.detector.detect(
            project_id="project-a",
            candidates=[candidate("cand-2", "El sistema no utiliza SQLite local.",
                                  category="CONSTRAINT")],
            memories=[memory("mem-2", "El sistema utiliza SQLite local.",
                             category="FACT")],
        )
        self.assertEqual(findings, [])

    def test_only_proposed_candidates_and_current_memories_in_same_project(self):
        findings = self.detector.detect(
            project_id="project-a",
            candidates=[
                candidate("cand-active", "El sistema no utiliza SQLite local."),
                candidate("cand-rejected", "El sistema no utiliza SQLite local.",
                          status="REJECTED"),
                candidate("cand-other", "El sistema no utiliza SQLite local.",
                          project_id="project-b"),
            ],
            memories=[
                memory("mem-old", "El sistema utiliza SQLite local."),
                memory("mem-new", "El sistema utiliza SQLite local.",
                       supersedes_memory_id="mem-old"),
                memory("mem-other", "El sistema utiliza SQLite local.",
                       project_id="project-b"),
            ],
        )
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].right_id, "mem-new")

    def test_same_polarity_and_short_claims_are_not_flagged(self):
        findings = self.detector.detect(
            project_id="project-a",
            candidates=[candidate("cand-1", "El sistema utiliza SQLite local.")],
            memories=[memory("mem-1", "El sistema utiliza SQLite local.")],
        )
        self.assertEqual(findings, [])

        findings = self.detector.detect(
            project_id="project-a",
            candidates=[candidate("cand-2", "No aplica.")],
            memories=[memory("mem-2", "Aplica.")],
        )
        self.assertEqual(findings, [])

    def test_quoted_negation_is_not_treated_as_asserted_polarity(self):
        findings = self.detector.detect(
            project_id="project-a",
            candidates=[candidate(
                "cand-quoted",
                'El sistema registra la frase "no utiliza SQLite local".',
            )],
            memories=[memory(
                "mem-quoted",
                'El sistema registra la frase "utiliza SQLite local".',
            )],
        )
        self.assertEqual(findings, [])

    def test_spanish_double_negation_is_not_interpreted_as_negative_claim(self):
        findings = self.detector.detect(
            project_id="project-a",
            candidates=[candidate(
                "cand-double", "El sistema no deja de utilizar SQLite local."
            )],
            memories=[memory(
                "mem-double", "El sistema deja de utilizar SQLite local."
            )],
        )
        self.assertEqual(findings, [])

    def test_english_litotes_is_not_interpreted_as_negative_claim(self):
        findings = self.detector.detect(
            project_id="project-a",
            candidates=[candidate(
                "cand-litotes", "The service is not uncommon in production."
            )],
            memories=[memory(
                "mem-litotes", "The service is uncommon in production."
            )],
        )
        self.assertEqual(findings, [])
    def test_record_limit_and_project_validation(self):
        with self.assertRaises(ValidationError):
            self.detector.detect(project_id=" ")
        records = [
            candidate(f"cand-{index}", f"El sistema utiliza servicio {index}.")
            for index in range(2_001)
        ]
        with self.assertRaises(ValidationError):
            self.detector.detect(project_id="project-a", candidates=records)


if __name__ == "__main__":
    unittest.main()
