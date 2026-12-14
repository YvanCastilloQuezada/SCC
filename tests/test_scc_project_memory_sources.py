from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from scc_core.errors import ConflictError, NotFoundError, ValidationError
from scc_core.project_memory import ProjectMemoryStore
from scc_core.project_memory_sources import ProjectMemorySourceStore
from scc_core.store import SQLiteStore


class ProjectMemorySourceStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.database = Path(self.temp.name) / "scc.sqlite3"
        self.core = SQLiteStore(self.database)
        self.project = self.core.create_project("Source registry")
        self.other = self.core.create_project("Other project")
        self.memory = ProjectMemoryStore(self.database)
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

    def add_memory_for(self, source, **overrides):
        values = {
            "project_id": self.project.project_id,
            "category": "DECISION",
            "content": "Adoptar arquitectura modular",
            "source_type": source.source_type,
            "source_ref": source.source_ref,
            "source_digest": source.content_digest,
        }
        values.update(overrides)
        return self.memory.add_memory(**values)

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

    def test_accepted_memory_links_to_exact_registered_source_revision(self):
        source = self.register()
        item = self.add_memory_for(source)
        link = self.sources.link_memory(
            project_id=self.project.project_id,
            memory_id=item.memory_id,
            source_id=source.source_id,
        )
        self.assertEqual(link.memory_id, item.memory_id)
        self.assertEqual(link.source_id, source.source_id)
        found = self.sources.get_source_for_memory(
            project_id=self.project.project_id, memory_id=item.memory_id
        )
        self.assertEqual(found.source_id, source.source_id)
        self.assertEqual(found.content_digest, self.digest)

    def test_link_is_idempotent_for_same_memory_and_source(self):
        source = self.register()
        item = self.add_memory_for(source)
        first = self.sources.link_memory(
            project_id=self.project.project_id,
            memory_id=item.memory_id,
            source_id=source.source_id,
        )
        second = self.sources.link_memory(
            project_id=self.project.project_id,
            memory_id=item.memory_id,
            source_id=source.source_id,
        )
        self.assertEqual(first, second)

    def test_memory_cannot_be_linked_to_a_different_primary_source(self):
        first_source = self.register()
        second_source = self.register(content_digest="b" * 64)
        item = self.add_memory_for(first_source)
        self.sources.link_memory(
            project_id=self.project.project_id,
            memory_id=item.memory_id,
            source_id=first_source.source_id,
        )
        with self.assertRaises(ConflictError):
            self.sources.link_memory(
                project_id=self.project.project_id,
                memory_id=item.memory_id,
                source_id=second_source.source_id,
            )

    def test_link_rejects_mismatched_source_provenance(self):
        source = self.register()
        item = self.add_memory_for(source, source_digest="b" * 64)
        with self.assertRaises(ValidationError):
            self.sources.link_memory(
                project_id=self.project.project_id,
                memory_id=item.memory_id,
                source_id=source.source_id,
            )

    def test_link_cannot_cross_project_boundaries(self):
        source = self.register()
        item = self.add_memory_for(source)
        with self.assertRaises(NotFoundError):
            self.sources.link_memory(
                project_id=self.other.project_id,
                memory_id=item.memory_id,
                source_id=source.source_id,
            )
        with self.assertRaises(NotFoundError):
            self.sources.get_source_for_memory(
                project_id=self.other.project_id, memory_id=item.memory_id
            )

    def test_source_links_are_append_only(self):
        source = self.register()
        item = self.add_memory_for(source)
        self.sources.link_memory(
            project_id=self.project.project_id,
            memory_id=item.memory_id,
            source_id=source.source_id,
        )
        with sqlite3.connect(self.database) as conn:
            with self.assertRaisesRegex(sqlite3.IntegrityError, "append-only"):
                conn.execute(
                    """UPDATE project_memory_source_links SET source_id=?
                       WHERE project_id=? AND memory_id=?""",
                    ("different", self.project.project_id, item.memory_id),
                )
            with self.assertRaisesRegex(sqlite3.IntegrityError, "append-only"):
                conn.execute(
                    """DELETE FROM project_memory_source_links
                       WHERE project_id=? AND memory_id=?""",
                    (self.project.project_id, item.memory_id),
                )


if __name__ == "__main__":
    unittest.main()
