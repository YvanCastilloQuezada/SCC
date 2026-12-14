from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from scc_core.errors import NotFoundError, ValidationError
from scc_core.project_memory_sources import ProjectMemorySourceStore
from scc_core.store import SQLiteStore


class ProjectMemorySourceStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.database = Path(self.temp.name) / "scc.sqlite3"
        self.core = SQLiteStore(self.database)
        self.project = self.core.create_project("Source registry")
        self.other = self.core.create_project("Other project")
        self.sources = ProjectMemorySourceStore(self.database)
        self.digest = "a" * 64

    def tearDown(self):
        self.temp.cleanup()

    def register(self, **overrides):
        values = {
            "project_id": self.project.project_id,
            "source_type": "DOCUMENT",
            "source_ref": "docs/architecture.md",
            "title": "Architecture decisions",
            "content_digest": self.digest,
            "media_type": "text/markdown",
        }
        values.update(overrides)
        return self.sources.register_source(**values)

    def test_source_registration_persists_provenance_metadata(self):
        source = self.register()
        reopened = ProjectMemorySourceStore(self.database)
        found = reopened.get_source(
            project_id=self.project.project_id, source_id=source.source_id
        )
        self.assertEqual(found.source_ref, "docs/architecture.md")
        self.assertEqual(found.content_digest, self.digest)
        self.assertEqual(found.media_type, "text/markdown")

    def test_registration_is_idempotent_for_same_source_revision(self):
        first = self.register()
        duplicate = self.register(title="Different display title")
        self.assertEqual(first.source_id, duplicate.source_id)
        self.assertEqual(len(self.sources.list_sources(project_id=self.project.project_id)), 1)

    def test_new_digest_registers_a_new_source_revision(self):
        first = self.register()
        second = self.register(content_digest="b" * 64)
        self.assertNotEqual(first.source_id, second.source_id)
        self.assertEqual(len(self.sources.list_sources(project_id=self.project.project_id)), 2)

    def test_source_reads_are_project_scoped(self):
        source = self.register()
        with self.assertRaises(NotFoundError):
            self.sources.get_source(
                project_id=self.other.project_id, source_id=source.source_id
            )
        self.assertEqual(self.sources.list_sources(project_id=self.other.project_id), [])

    def test_invalid_project_and_digest_are_rejected(self):
        with self.assertRaises(NotFoundError):
            self.register(project_id="missing")
        with self.assertRaises(ValidationError):
            self.register(content_digest="NOT-A-SHA256")

    def test_source_registry_is_append_only(self):
        source = self.register()
        with sqlite3.connect(self.database) as conn:
            with self.assertRaisesRegex(sqlite3.IntegrityError, "append-only"):
                conn.execute(
                    "UPDATE project_memory_sources SET title='changed' WHERE source_id=?",
                    (source.source_id,),
                )
            with self.assertRaisesRegex(sqlite3.IntegrityError, "append-only"):
                conn.execute(
                    "DELETE FROM project_memory_sources WHERE source_id=?",
                    (source.source_id,),
                )


if __name__ == "__main__":
    unittest.main()
