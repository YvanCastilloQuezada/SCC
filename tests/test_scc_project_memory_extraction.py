from __future__ import annotations

import unittest

from scc_core.errors import ValidationError
from scc_core.project_memory_extraction import RuleBasedProjectMemoryExtractor


class RuleBasedProjectMemoryExtractorTests(unittest.TestCase):
    def setUp(self):
        self.extractor = RuleBasedProjectMemoryExtractor()

    def test_extracts_explicit_decision_constraint_fact_and_note(self):
        text = (
            "Se decidió mantener SCC independiente.\n\n"
            "Restricción: no debe ejecutar acciones sin autorización.\n\n"
            "Hecho verificado: el repositorio usa SQLite.\n\n"
            "Revisar el esquema de memoria en la siguiente iteración."
        )
        results = self.extractor.extract(text)
        self.assertEqual(
            [item.category for item in results],
            ["DECISION", "CONSTRAINT", "FACT", "NOTE"],
        )
        self.assertTrue(all(item.requires_human_review for item in results))
        self.assertTrue(all(item.extractor_version == "rule-extractor-v1" for item in results))

    def test_preserves_exact_evidence_and_offsets(self):
        text = "Introducción.\n\nSe decidió usar SQLite.\n\nCierre."
        results = self.extractor.extract(text)
        decision = results[1]
        self.assertEqual(
            text[decision.start_offset:decision.end_offset],
            decision.evidence_text,
        )
        self.assertEqual(decision.content, "Se decidió usar SQLite.")
        self.assertEqual(decision.rule_id, "decision-explicit-v1")

    def test_ambiguous_claims_fall_back_to_note(self):
        results = self.extractor.extract(
            "El sistema tiene tres módulos.\n\n"
            "La plataforma es escalable."
        )
        self.assertEqual([item.category for item in results], ["NOTE", "NOTE"])
        self.assertTrue(all(item.rule_id == "fallback-unclassified-v1" for item in results))

    def test_english_explicit_signals_are_supported(self):
        results = self.extractor.extract(
            "We decided to retain project isolation.\n\n"
            "The service must not write memory automatically.\n\n"
            "Verified fact: the database is SQLite."
        )
        self.assertEqual(
            [item.category for item in results],
            ["DECISION", "CONSTRAINT", "FACT"],
        )

    def test_rejects_invalid_empty_and_oversized_inputs(self):
        for value in (None, b"text", "", "  \n  "):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                self.extractor.extract(value)
        with self.assertRaises(ValidationError):
            self.extractor.extract("x" * 1_000_001)

    def test_rejects_oversized_paragraph_without_truncation(self):
        with self.assertRaises(ValidationError):
            self.extractor.extract("x" * 20_001)


if __name__ == "__main__":
    unittest.main()
