from __future__ import annotations

import hashlib
import sqlite3
import tempfile
import unittest
from pathlib import Path

from scc_core.errors import ConflictError, NotFoundError, ValidationError
from scc_core.project_memory_contradiction_evidence import (
    ProjectMemoryContradictionEvidenceStore,
)
from scc_core.project_memory_contradiction_review import (
    ProjectMemoryContradictionReviewQueue,
)
from scc_core.project_memory_sources import ProjectMemorySourceStore
from scc_core.store import SQLiteStore


class ProjectMemoryContradictionEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.database = Path(self.temp.name) / "scc.sqlite3"
        self.core = SQLiteStore(self.database)
        self.project = self.core.create_project("Evidence project")
        self.other = self.core.create_project("Other project")
        self.sources = ProjectMemorySourceStore(self.database)
        self.queue = ProjectMemoryContradictionReviewQueue(self.database)
        self.evidence = ProjectMemoryContradictionEvidenceStore(self.database)
        self.case = self.queue.create_case(
            project_id=self.project.project_id,
            left_content="El sistema no utiliza SQLite local.",
            right_content="El sistema utiliza SQLite local.",
            left_category="FACT", right_category="FACT",
            left_source_ref="architecture.md",
            right_source_ref="deployment.md",
        )
        raw = b"# Architecture\nThe system uses SQLite."
        self.source = self.sources.register_source(
            project_id=self.project.project_id, source_type="DOCUMENT",
            source_ref="architecture.md", title="Architecture",
            content_digest=hashlib.sha256(raw).hexdigest(),
            media_type="text/markdown",
        )

    def tearDown(self):
        self.temp.cleanup()

    def test_document_range_preserves_exact_revision_and_character_coordinates(self):
        text = "El sistema utiliza SQLite."
        item, created = self.evidence.record_evidence(
            project_id=self.project.project_id, case_id=self.case.case_id,
            side="RIGHT", provenance_status="DOCUMENT_RANGE_RESOLVED",
            source_id=self.source.source_id, source_ref=self.source.source_ref,
            content_digest=self.source.content_digest, media_type=self.source.media_type,
            coordinate_space="document_text_chars", start_offset=120,
            end_offset=120 + len(text), evidence_text=text,
        )
        self.assertTrue(created)
        self.assertEqual(item.coordinate_space, "document_text_chars")
        self.assertEqual(item.start_offset, 120)
        self.assertEqual(item.end_offset - item.start_offset, len(item.evidence_text))
        self.assertEqual(item.content_digest, self.source.content_digest)

    def test_recording_same_evidence_is_idempotent(self):
        values = dict(
            project_id=self.project.project_id, case_id=self.case.case_id,
            side="RIGHT", provenance_status="SOURCE_REVISION_ONLY",
            source_id=self.source.source_id, source_ref=self.source.source_ref,
            content_digest=self.source.content_digest, media_type=self.source.media_type,
        )
        first, created_first = self.evidence.record_evidence(**values)
        second, created_second = self.evidence.record_evidence(**values)
        self.assertTrue(created_first)
        self.assertFalse(created_second)
        self.assertEqual(first.evidence_id, second.evidence_id)
        self.assertEqual(len(self.evidence.list_case_evidence(
            project_id=self.project.project_id, case_id=self.case.case_id
        )), 1)

    def test_existing_side_cannot_be_rebound_to_different_provenance(self):
        values = dict(
            project_id=self.project.project_id, case_id=self.case.case_id,
            side="LEFT", provenance_status="SOURCE_REVISION_ONLY",
            source_id=self.source.source_id, source_ref=self.source.source_ref,
            content_digest=self.source.content_digest,
        )
        self.evidence.record_evidence(**values)
        with self.assertRaises(ConflictError):
            self.evidence.record_evidence(**dict(values, source_ref="different.md"))

    def test_legacy_unresolved_evidence_is_explicit(self):
        item, created = self.evidence.record_evidence(
            project_id=self.project.project_id, case_id=self.case.case_id,
            side="LEFT", provenance_status="LEGACY_UNRESOLVED",
            source_ref="old-manual-reference",
        )
        self.assertTrue(created)
        self.assertIsNone(item.source_id)
        self.assertIsNone(item.content_digest)
        self.assertIsNone(item.coordinate_space)

    def test_project_scope_and_foreign_source_are_enforced(self):
        with self.assertRaises(NotFoundError):
            self.evidence.record_evidence(
                project_id=self.other.project_id, case_id=self.case.case_id,
                side="LEFT", provenance_status="LEGACY_UNRESOLVED",
                source_ref="foreign",
            )
        with self.assertRaises(NotFoundError):
            self.evidence.record_evidence(
                project_id=self.project.project_id, case_id=self.case.case_id,
                side="LEFT", provenance_status="SOURCE_REVISION_ONLY",
                source_id="missing-source", source_ref="missing",
                content_digest="a" * 64,
            )

    def test_invalid_coordinates_and_digest_are_rejected(self):
        base = dict(
            project_id=self.project.project_id, case_id=self.case.case_id,
            side="LEFT", provenance_status="DOCUMENT_RANGE_RESOLVED",
            source_id=self.source.source_id, source_ref=self.source.source_ref,
            content_digest=self.source.content_digest,
            media_type=self.source.media_type,
        )
        with self.assertRaises(ValidationError):
            self.evidence.record_evidence(**dict(
                base, coordinate_space="document_text_chars",
                start_offset=5, end_offset=4, evidence_text="x",
            ))
        with self.assertRaises(ValidationError):
            self.evidence.record_evidence(**dict(
                base, content_digest="bad",
                coordinate_space="document_text_chars",
                start_offset=0, end_offset=1, evidence_text="x",
            ))

    def test_evidence_is_append_only(self):
        item, _ = self.evidence.record_evidence(
            project_id=self.project.project_id, case_id=self.case.case_id,
            side="LEFT", provenance_status="LEGACY_UNRESOLVED",
            source_ref="legacy:statement",
        )
        with sqlite3.connect(self.database) as conn:
            with self.assertRaisesRegex(sqlite3.IntegrityError, "append-only"):
                conn.execute(
                    "UPDATE project_contradiction_case_evidence SET source_ref='changed' WHERE evidence_id=?",
                    (item.evidence_id,),
                )
            with self.assertRaisesRegex(sqlite3.IntegrityError, "append-only"):
                conn.execute(
                    "DELETE FROM project_contradiction_case_evidence WHERE evidence_id=?",
                    (item.evidence_id,),
                )


if __name__ == "__main__":
    unittest.main()
