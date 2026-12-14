from __future__ import annotations

import json
import unittest
from pathlib import Path

from scc_core.project_memory_contradiction_evaluation import (
    ProjectMemoryContradictionEvaluator,
    validate_human_reviewed_corpus,
)


class ProjectMemoryContradictionEvaluatorTests(unittest.TestCase):
    def setUp(self):
        self.evaluator = ProjectMemoryContradictionEvaluator()
        self.fixture_path = (
            Path(__file__).parent / "fixtures"
            / "project_memory_contradictions_v1.json"
        )

    def test_versioned_corpus_metrics_and_case_traceability(self):
        corpus = json.loads(self.fixture_path.read_text(encoding="utf-8"))
        report = self.evaluator.evaluate(
            cases=corpus["cases"], corpus_version=corpus["corpus_version"]
        )

        self.assertEqual(report.total_cases, 8)
        self.assertEqual(report.detector_version, "explicit-polarity-detector-v1")
        self.assertEqual(report.tp, 2)
        self.assertEqual(report.fp, 0)
        self.assertEqual(report.fn, 0)
        self.assertEqual(report.tn, 3)
        self.assertEqual(report.precision, 1.0)
        self.assertEqual(report.recall, 1.0)
        self.assertEqual(report.specificity, 1.0)
        self.assertEqual(report.f1, 1.0)
        self.assertEqual(report.decided_cases, 5)
        self.assertEqual(report.coverage, 1.0)
        self.assertEqual(report.abstentions, 0)
        self.assertEqual(report.gold_abstain_cases, 3)
        self.assertEqual(
            [item.case_id for item in report.cases],
            [item["case_id"] for item in corpus["cases"]],
        )
        self.assertTrue(all(
            item.expected == item.actual
            for item in report.cases
        ))
        self.assertEqual(report.to_dict()["corpus_version"], "contradiction-pairs-v1")

    def test_abstentions_are_not_counted_as_true_negatives(self):
        cases = [
            {
                "case_id": "ambiguous",
                "left_content": "Actualmente el sistema no utiliza SQLite local.",
                "right_content": "El sistema utiliza SQLite local.",
                "left_category": "FACT",
                "right_category": "FACT",
                "expected": "CONFLICT",
            }
        ]
        report = self.evaluator.evaluate(cases=cases, corpus_version="test-v1")
        self.assertEqual(report.tp, 0)
        self.assertEqual(report.fp, 0)
        self.assertEqual(report.fn, 0)
        self.assertEqual(report.tn, 0)
        self.assertEqual(report.abstentions, 1)
        self.assertEqual(report.conflict_abstentions, 1)
        self.assertEqual(report.coverage, 0.0)
        self.assertIsNone(report.precision)
        self.assertIsNone(report.recall)

    def test_human_annotation_provenance_is_preserved(self):
        case = {
            "case_id": "reviewed-001",
            "left_content": "El sistema no utiliza SQLite local.",
            "right_content": "El sistema utiliza SQLite local.",
            "left_category": "FACT",
            "right_category": "FACT",
            "expected": "CONFLICT",
            "left_source_ref": "internal-doc-a#section-4",
            "right_source_ref": "internal-doc-b#section-2",
            "reviewer": "architecture-reviewer",
            "reviewed_at": "2026-12-14T10:00:00Z",
            "annotation_rationale": "Misma proposición y alcance; polaridad opuesta.",
        }
        report = self.evaluator.evaluate(
            cases=[case], corpus_version="reviewed-test-v1"
        )
        result = report.cases[0]
        self.assertEqual(result.left_source_ref, "internal-doc-a#section-4")
        self.assertEqual(result.right_source_ref, "internal-doc-b#section-2")
        self.assertEqual(result.reviewer, "architecture-reviewer")
        self.assertEqual(result.reviewed_at, "2026-12-14T10:00:00Z")
        self.assertEqual(
            result.annotation_rationale,
            "Misma proposición y alcance; polaridad opuesta.",
        )

    def test_blank_annotation_provenance_is_rejected(self):
        case = {
            "case_id": "reviewed-blank",
            "left_content": "El sistema utiliza SQLite local.",
            "right_content": "El sistema utiliza SQLite local.",
            "left_category": "FACT",
            "right_category": "FACT",
            "expected": "NO_CONFLICT",
            "reviewer": " ",
        }
        with self.assertRaisesRegex(ValueError, "invalid optional field: reviewer"):
            self.evaluator.evaluate(
                cases=[case], corpus_version="reviewed-test-v1"
            )

    def test_human_reviewed_corpus_requires_complete_provenance(self):
        case = {
            "case_id": "reviewed-001",
            "left_content": "El sistema no utiliza SQLite local.",
            "right_content": "El sistema utiliza SQLite local.",
            "left_category": "FACT",
            "right_category": "FACT",
            "expected": "CONFLICT",
            "left_source_ref": "internal-doc-a#section-4",
            "right_source_ref": "internal-doc-b#section-2",
            "reviewer": "architecture-reviewer",
            "reviewed_at": "2026-12-14T10:00:00Z",
            "annotation_rationale": "Misma proposición y alcance; polaridad opuesta.",
        }
        validate_human_reviewed_corpus({"cases": [case]})

    def test_human_reviewed_corpus_rejects_missing_provenance(self):
        case = {
            "case_id": "synthetic-001",
            "left_content": "El sistema utiliza SQLite local.",
            "right_content": "El sistema utiliza SQLite local.",
            "left_category": "FACT",
            "right_category": "FACT",
            "expected": "NO_CONFLICT",
        }
        with self.assertRaisesRegex(ValueError, "left_source_ref"):
            validate_human_reviewed_corpus({"cases": [case]})

    def test_human_reviewed_corpus_rejects_invalid_timestamp(self):
        case = {
            "case_id": "reviewed-invalid-date",
            "left_content": "El sistema utiliza SQLite local.",
            "right_content": "El sistema utiliza SQLite local.",
            "left_category": "FACT",
            "right_category": "FACT",
            "expected": "NO_CONFLICT",
            "left_source_ref": "internal-doc-a#section-4",
            "right_source_ref": "internal-doc-b#section-2",
            "reviewer": "architecture-reviewer",
            "reviewed_at": "yesterday",
            "annotation_rationale": "Reviewed.",
        }
        with self.assertRaisesRegex(ValueError, "ISO 8601"):
            validate_human_reviewed_corpus({"cases": [case]})

    def test_human_reviewed_corpus_rejects_timestamp_without_timezone(self):
        case = {
            "case_id": "reviewed-naive-date",
            "left_content": "El sistema utiliza SQLite local.",
            "right_content": "El sistema utiliza SQLite local.",
            "left_category": "FACT",
            "right_category": "FACT",
            "expected": "NO_CONFLICT",
            "left_source_ref": "document-a#section-4",
            "right_source_ref": "document-b#section-2",
            "reviewer": "architecture-reviewer",
            "reviewed_at": "2026-12-14T10:00:00",
            "annotation_rationale": "Reviewed.",
        }
        with self.assertRaisesRegex(ValueError, "timezone offset"):
            validate_human_reviewed_corpus({"cases": [case]})

    def test_duplicate_case_ids_are_rejected(self):
        case = {
            "case_id": "duplicate",
            "left_content": "El sistema utiliza SQLite local.",
            "right_content": "El sistema utiliza SQLite local.",
            "left_category": "FACT",
            "right_category": "FACT",
            "expected": "NO_CONFLICT",
        }
        with self.assertRaisesRegex(ValueError, "duplicate case_id"):
            self.evaluator.evaluate(
                cases=[case, case], corpus_version="test-v1"
            )

    def test_invalid_gold_label_is_rejected(self):
        case = {
            "case_id": "invalid-label",
            "left_content": "El sistema utiliza SQLite local.",
            "right_content": "El sistema utiliza SQLite local.",
            "left_category": "FACT",
            "right_category": "FACT",
            "expected": "MAYBE",
        }
        with self.assertRaisesRegex(ValueError, "unsupported expected label"):
            self.evaluator.evaluate(cases=[case], corpus_version="test-v1")


if __name__ == "__main__":
    unittest.main()
