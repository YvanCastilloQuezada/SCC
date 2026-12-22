from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from scc_core.errors import ConflictError, NotFoundError, ValidationError
from scc_core.project_memory import ProjectMemoryStore
from scc_core.store import SQLiteStore


class ProjectMemoryStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.database = Path(self.temp.name) / "scc.sqlite3"
        self.core = SQLiteStore(self.database)
        self.project = self.core.create_project("Project memory")
        self.other = self.core.create_project("Other project")
        self.memory = ProjectMemoryStore(self.database)

    def tearDown(self):
        self.temp.cleanup()

    def add(self, content="Adoptar estructura modular"):
        return self.memory.add_memory(
            project_id=self.project.project_id,
            category="DECISION",
            content=content,
            source_type="MANUAL",
            source_ref="meeting:2026-12-14",
        )

    def test_memory_is_persistent_and_provenance_is_returned(self):
        item = self.add()
        reopened = ProjectMemoryStore(self.database)
        found = reopened.get_memory(
            project_id=self.project.project_id, memory_id=item.memory_id
        )
        self.assertEqual(found.content, "Adoptar estructura modular")
        self.assertEqual(found.source_ref, "meeting:2026-12-14")
        self.assertEqual(found.source_type, "MANUAL")

    def test_project_scope_prevents_cross_project_reads(self):
        item = self.add()
        with self.assertRaises(NotFoundError):
            self.memory.get_memory(
                project_id=self.other.project_id, memory_id=item.memory_id
            )
        self.assertEqual(
            self.memory.search_memory(project_id=self.other.project_id), []
        )

    def test_search_filters_category_and_hides_superseded_records(self):
        old = self.add("Usar almacenamiento temporal")
        new = self.memory.add_memory(
            project_id=self.project.project_id,
            category="DECISION",
            content="Usar almacenamiento persistente",
            source_type="DOCUMENT",
            source_ref="docs/architecture.md#storage",
            supersedes_memory_id=old.memory_id,
        )
        results = self.memory.search_memory(
            project_id=self.project.project_id, query="almacenamiento",
            category="DECISION",
        )
        self.assertEqual([item.memory_id for item in results], [new.memory_id])
        self.assertEqual(
            self.memory.get_memory(
                project_id=self.project.project_id, memory_id=old.memory_id
            ).content,
            "Usar almacenamiento temporal",
        )

    def test_supersession_cannot_cross_project_or_happen_twice(self):
        item = self.add()
        with self.assertRaises(ValidationError):
            self.memory.add_memory(
                project_id=self.other.project_id, category="FACT",
                content="Dato", source_type="MANUAL", source_ref="note:1",
                supersedes_memory_id=item.memory_id,
            )
        self.memory.add_memory(
            project_id=self.project.project_id, category="FACT",
            content="Dato actualizado", source_type="MANUAL", source_ref="note:2",
            supersedes_memory_id=item.memory_id,
        )
        with self.assertRaises(ConflictError):
            self.memory.add_memory(
                project_id=self.project.project_id, category="FACT",
                content="Otro dato", source_type="MANUAL", source_ref="note:3",
                supersedes_memory_id=item.memory_id,
            )

    def test_records_are_append_only(self):
        item = self.add()
        with sqlite3.connect(self.database) as conn:
            with self.assertRaisesRegex(sqlite3.IntegrityError, "append-only"):
                conn.execute(
                    "UPDATE project_memory_items SET content='changed' WHERE memory_id=?",
                    (item.memory_id,),
                )
            with self.assertRaisesRegex(sqlite3.IntegrityError, "append-only"):
                conn.execute(
                    "DELETE FROM project_memory_items WHERE memory_id=?",
                    (item.memory_id,),
                )

    def test_invalid_project_and_source_are_rejected(self):
        with self.assertRaises(NotFoundError):
            self.memory.add_memory(
                project_id="missing", category="FACT", content="Dato",
                source_type="MANUAL", source_ref="note:1",
            )
        with self.assertRaises(ValidationError):
            self.memory.add_memory(
                project_id=self.project.project_id, category="FACT",
                content="Dato", source_type="UNKNOWN", source_ref="note:1",
            )


if __name__ == "__main__":
    unittest.main()
