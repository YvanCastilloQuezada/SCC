from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import sqlite3
import tempfile
import unittest
from pathlib import Path

from scc_core.errors import ConflictError, NotFoundError, ValidationError
from scc_core.project_memory_contradiction_review import (
    ProjectMemoryContradictionReviewQueue,
)
from scc_core.store import SQLiteStore


class ProjectMemoryContradictionReviewQueueTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.database = Path(self.temp.name) / "scc.sqlite3"
        self.core = SQLiteStore(self.database)
        self.project = self.core.create_project("Contradiction review")
        self.other = self.core.create_project("Other project")
        self.queue = ProjectMemoryContradictionReviewQueue(self.database)

    def tearDown(self):
        self.temp.cleanup()

    def create(self, **overrides):
        values = {
            "project_id": self.project.project_id,
            "left_content": "El sistema no utiliza SQLite local.",
            "right_content": "El sistema utiliza SQLite local.",
            "left_category": "FACT",
            "right_category": "FACT",
            "left_source_ref": "architecture.md#section-2",
            "right_source_ref": "deployment.md#section-5",
        }
        values.update(overrides)
        return self.queue.create_case(**values)

    def test_pair_is_preserved_exactly_and_starts_pending(self):
        left = "  El sistema NO utiliza SQLite local.  "
        case = self.create(left_content=left)
        self.assertEqual(case.left_content, left)
        self.assertEqual(case.status, "PENDING_REVIEW")
        self.assertIsNone(case.expected)
        self.assertEqual(
            self.queue.list_cases(
                project_id=self.project.project_id, status="PENDING_REVIEW"
            )[0].case_id,
            case.case_id,
        )

    def test_review_records_label_reviewer_and_rationale(self):
        case = self.create()
        reviewed = self.queue.review_case(
            project_id=self.project.project_id,
            case_id=case.case_id,
            expected="CONFLICT",
            reviewer="architect-reviewer",
            reviewed_at="2026-12-14T15:00:00-05:00",
            annotation_rationale="Misma proposición, misma categoría y polaridad opuesta.",
        )
        self.assertEqual(reviewed.status, "REVIEWED")
        self.assertEqual(reviewed.expected, "CONFLICT")
        self.assertEqual(reviewed.reviewer, "architect-reviewer")
        self.assertEqual(reviewed.reviewed_at, "2026-12-14T15:00:00-05:00")

    def test_review_is_one_way(self):
        case = self.create()
        self.queue.review_case(
            project_id=self.project.project_id, case_id=case.case_id,
            expected="ABSTAIN", reviewer="reviewer",
            annotation_rationale="El alcance temporal no es verificable.",
        )
        with self.assertRaises(ConflictError):
            self.queue.review_case(
                project_id=self.project.project_id, case_id=case.case_id,
                expected="NO_CONFLICT", reviewer="reviewer",
                annotation_rationale="Intento de cambiar etiqueta.",
            )

    def test_pending_cases_are_never_exported(self):
        self.create()
        with self.assertRaisesRegex(ValidationError, "no reviewed cases"):
            self.queue.export_reviewed_corpus(
                project_id=self.project.project_id, corpus_version="review-v1"
            )

    def test_export_contains_only_reviewed_cases_and_strict_provenance(self):
        reviewed = self.create()
        pending = self.create(left_source_ref="other-a#p1", right_source_ref="other-b#p2")
        self.queue.review_case(
            project_id=self.project.project_id, case_id=reviewed.case_id,
            expected="CONFLICT", reviewer="reviewer",
            reviewed_at="2026-12-14T15:00:00-05:00",
            annotation_rationale="Afirmaciones opuestas sobre la misma condición.",
        )
        payload = self.queue.export_reviewed_corpus(
            project_id=self.project.project_id, corpus_version="review-v1"
        )
        self.assertEqual(payload["corpus_version"], "review-v1")
        self.assertEqual(len(payload["cases"]), 1)
        item = payload["cases"][0]
        self.assertEqual(item["case_id"], reviewed.case_id)
        self.assertEqual(item["left_source_ref"], "architecture.md#section-2")
        self.assertEqual(item["right_source_ref"], "deployment.md#section-5")
        self.assertEqual(item["expected"], "CONFLICT")
        self.assertNotEqual(item["case_id"], pending.case_id)

    def test_project_scope_is_enforced(self):
        case = self.create()
        with self.assertRaises(NotFoundError):
            self.queue.get_case(
                project_id=self.other.project_id, case_id=case.case_id
            )
        with self.assertRaises(NotFoundError):
            self.queue.review_case(
                project_id=self.other.project_id, case_id=case.case_id,
                expected="CONFLICT", reviewer="reviewer",
                annotation_rationale="No debe cruzar proyectos.",
            )

    def test_invalid_review_metadata_is_rejected(self):
        case = self.create()
        for timestamp in ("yesterday", "2026-12-14T10:00:00"):
            with self.subTest(timestamp=timestamp):
                with self.assertRaises(ValidationError):
                    self.queue.review_case(
                        project_id=self.project.project_id, case_id=case.case_id,
                        expected="CONFLICT", reviewer="reviewer",
                        reviewed_at=timestamp, annotation_rationale="Review.",
                    )
        with self.assertRaises(ValidationError):
            self.queue.review_case(
                project_id=self.project.project_id, case_id=case.case_id,
                expected="UNKNOWN", reviewer="reviewer",
                annotation_rationale="Invalid label.",
            )

    def test_atomic_identity_allows_only_one_concurrent_insert(self):
        values = {
            "project_id": self.project.project_id,
            "left_content": "El sistema no utiliza SQLite local.",
            "right_content": "El sistema utiliza SQLite local.",
            "left_category": "FACT",
            "right_category": "FACT",
            "left_source_ref": "source-a#candidate-1",
            "right_source_ref": "source-b#memory-1",
            "identity_key": "a" * 64,
        }

        def create():
            return self.queue.create_case_if_absent(**values)

        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(lambda _: create(), range(16)))

        created = [case for case, was_created in results if was_created]
        existing = [case for case, was_created in results if not was_created]
        self.assertEqual(len(created), 1)
        self.assertEqual(len(existing), 15)
        self.assertEqual({case.case_id for case, _ in results}, {created[0].case_id})
        self.assertEqual(
            len(self.queue.list_cases(project_id=self.project.project_id)), 1
        )

    def test_atomic_identity_is_project_scoped_and_validated(self):
        values = {
            "project_id": self.project.project_id,
            "left_content": "Statement A",
            "right_content": "Statement B",
            "left_category": "FACT",
            "right_category": "FACT",
            "left_source_ref": "source-a",
            "right_source_ref": "source-b",
            "identity_key": "b" * 64,
        }
        first, created_first = self.queue.create_case_if_absent(**values)
        other_values = dict(values, project_id=self.other.project_id)
        second, created_second = self.queue.create_case_if_absent(**other_values)
        self.assertTrue(created_first)
        self.assertTrue(created_second)
        self.assertNotEqual(first.case_id, second.case_id)

        with self.assertRaises(ValidationError):
            self.queue.create_case_if_absent(**dict(values, identity_key="invalid"))

    def test_case_and_event_tables_are_append_only(self):
        case = self.create()
        with sqlite3.connect(self.database) as conn:
            with self.assertRaisesRegex(sqlite3.IntegrityError, "append-only"):
                conn.execute(
                    "UPDATE project_contradiction_review_cases SET left_content='changed' WHERE case_id=?",
                    (case.case_id,),
                )
            with self.assertRaisesRegex(sqlite3.IntegrityError, "append-only"):
                conn.execute(
                    "DELETE FROM project_contradiction_review_events WHERE case_id=?",
                    (case.case_id,),
                )


if __name__ == "__main__":
    unittest.main()
