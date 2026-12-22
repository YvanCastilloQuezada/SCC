from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from scc_core.errors import ConflictError, NotFoundError, ValidationError
from scc_core.project_memory import ProjectMemoryStore
from scc_core.project_memory_candidates import ProjectMemoryCandidateStore
from scc_core.project_memory_sources import ProjectMemorySourceStore
from scc_core.store import SQLiteStore


class ProjectMemoryCandidateStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.database = Path(self.temp.name) / "scc.sqlite3"
        self.core = SQLiteStore(self.database)
        self.project = self.core.create_project("Candidate review")
        self.other = self.core.create_project("Other project")
        self.memory = ProjectMemoryStore(self.database)
        self.sources = ProjectMemorySourceStore(self.database)
        self.candidates = ProjectMemoryCandidateStore(self.database)
        self.source = self.sources.register_source(
            project_id=self.project.project_id, source_type="DOCUMENT",
            source_ref="docs/brief.md", title="Project brief",
            content_digest="a" * 64, media_type="text/markdown",
        )

    def tearDown(self):
        self.temp.cleanup()

    def propose(self, **overrides):
        values = {
            "project_id": self.project.project_id,
            "source_id": self.source.source_id,
            "category": "FACT",
            "content": "El proyecto prioriza la accesibilidad peatonal.",
        }
        values.update(overrides)
        return self.candidates.propose(**values)

    def test_proposal_is_pending_and_persisted(self):
        candidate = self.propose()
        found = self.candidates.get_candidate(
            project_id=self.project.project_id, candidate_id=candidate.candidate_id
        )
        self.assertEqual(found.status, "PROPOSED")
        self.assertIsNone(found.memory_id)
        self.assertEqual(len(self.candidates.list_candidates(
            project_id=self.project.project_id, status="PROPOSED"
        )), 1)
        self.assertEqual(self.memory.search_memory(project_id=self.project.project_id), [])

    def test_acceptance_atomically_creates_memory_and_source_link(self):
        candidate = self.propose()
        item = self.candidates.accept(
            project_id=self.project.project_id,
            candidate_id=candidate.candidate_id,
            review_note="Contrastado con el documento vigente.",
        )
        self.assertEqual(item.source_digest, "a" * 64)
        linked = self.sources.get_source_for_memory(
            project_id=self.project.project_id, memory_id=item.memory_id
        )
        self.assertEqual(linked.source_id, self.source.source_id)
        reviewed = self.candidates.get_candidate(
            project_id=self.project.project_id, candidate_id=candidate.candidate_id
        )
        self.assertEqual(reviewed.status, "ACCEPTED")
        self.assertEqual(reviewed.memory_id, item.memory_id)
        self.assertEqual(reviewed.review_note, "Contrastado con el documento vigente.")

    def test_rejected_candidate_never_enters_memory(self):
        candidate = self.propose()
        rejected = self.candidates.reject(
            project_id=self.project.project_id,
            candidate_id=candidate.candidate_id, review_note="No verificable.",
        )
        self.assertEqual(rejected.status, "REJECTED")
        self.assertEqual(self.memory.search_memory(project_id=self.project.project_id), [])

    def test_review_is_one_way_and_cannot_be_repeated(self):
        candidate = self.propose()
        self.candidates.accept(
            project_id=self.project.project_id, candidate_id=candidate.candidate_id
        )
        with self.assertRaises(ConflictError):
            self.candidates.reject(
                project_id=self.project.project_id, candidate_id=candidate.candidate_id
            )

    def test_candidate_and_source_are_project_scoped(self):
        candidate = self.propose()
        with self.assertRaises(NotFoundError):
            self.candidates.get_candidate(
                project_id=self.other.project_id, candidate_id=candidate.candidate_id
            )
        with self.assertRaises(NotFoundError):
            self.candidates.propose(
                project_id=self.other.project_id, source_id=self.source.source_id,
                category="FACT", content="Cross-project content",
            )

    def test_invalid_candidate_content_and_status_are_rejected(self):
        with self.assertRaises(ValidationError):
            self.propose(content=" ")
        with self.assertRaises(ValidationError):
            self.candidates.list_candidates(
                project_id=self.project.project_id, status="UNKNOWN"
            )


    def test_candidate_evidence_is_project_scoped_and_append_only(self):
        candidate = self.propose()
        with sqlite3.connect(self.database) as conn:
            conn.execute(
                """INSERT INTO project_memory_candidate_evidence
                   (evidence_id,project_id,candidate_id,rule_id,extractor_version,
                    coordinate_space,start_offset,end_offset,evidence_text,created_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?)""",
                ("evi-test", self.project.project_id, candidate.candidate_id,
                 "test-rule", "test-v1", "candidate_text_chars", 0, 10,
                 "Evidence text", "2026-12-14T00:00:00Z"),
            )
            with self.assertRaisesRegex(sqlite3.IntegrityError, "append-only"):
                conn.execute(
                    "UPDATE project_memory_candidate_evidence SET evidence_text='changed' WHERE evidence_id=?",
                    ("evi-test",),
                )
            with self.assertRaisesRegex(sqlite3.IntegrityError, "append-only"):
                conn.execute(
                    "DELETE FROM project_memory_candidate_evidence WHERE evidence_id=?",
                    ("evi-test",),
                )
        evidence = self.candidates.list_candidate_evidence(
            project_id=self.project.project_id, candidate_id=candidate.candidate_id
        )
        self.assertEqual(len(evidence), 1)
        self.assertEqual(evidence[0].evidence_text, "Evidence text")
        self.assertEqual(
            self.candidates.list_candidate_evidence(
                project_id=self.other.project_id, candidate_id=candidate.candidate_id
            ),
            [],
        )

    def test_candidate_records_and_events_are_append_only(self):
        candidate = self.propose()
        with sqlite3.connect(self.database) as conn:
            with self.assertRaisesRegex(sqlite3.IntegrityError, "append-only"):
                conn.execute(
                    "UPDATE project_memory_candidates SET content='tampered' WHERE candidate_id=?",
                    (candidate.candidate_id,),
                )
            with self.assertRaisesRegex(sqlite3.IntegrityError, "append-only"):
                conn.execute(
                    "DELETE FROM project_memory_candidate_events WHERE candidate_id=?",
                    (candidate.candidate_id,),
                )


    def test_acceptance_persists_exact_immutable_lineage(self):
        candidate = self.propose()
        item = self.candidates.accept(
            project_id=self.project.project_id,
            candidate_id=candidate.candidate_id,
            review_note="Human review completed.",
        )
        lineage = self.candidates.get_acceptance_lineage(
            project_id=self.project.project_id,
            candidate_id=candidate.candidate_id,
        )
        self.assertEqual(lineage.project_id, self.project.project_id)
        self.assertEqual(lineage.candidate_id, candidate.candidate_id)
        self.assertEqual(lineage.memory_id, item.memory_id)
        self.assertEqual(lineage.source_id, self.source.source_id)
        self.assertEqual(lineage.source_type, "DOCUMENT")
        self.assertEqual(lineage.source_ref, "docs/brief.md")
        self.assertEqual(lineage.source_digest, "a" * 64)
        with sqlite3.connect(self.database) as conn:
            event = conn.execute(
                """SELECT event_type,memory_id,occurred_at FROM project_memory_candidate_events
                   WHERE project_id=? AND candidate_id=? AND event_seq=?""",
                (self.project.project_id, candidate.candidate_id,
                 lineage.acceptance_event_seq),
            ).fetchone()
            self.assertEqual(event, ("ACCEPTED", item.memory_id, lineage.accepted_at))
            with self.assertRaisesRegex(sqlite3.IntegrityError, "append-only"):
                conn.execute(
                    """UPDATE project_memory_candidate_acceptance_lineage
                       SET source_ref='forged' WHERE lineage_id=?""",
                    (lineage.lineage_id,),
                )
            with self.assertRaisesRegex(sqlite3.IntegrityError, "append-only"):
                conn.execute(
                    "DELETE FROM project_memory_candidate_acceptance_lineage WHERE lineage_id=?",
                    (lineage.lineage_id,),
                )
        with self.assertRaises(NotFoundError):
            self.candidates.get_acceptance_lineage(
                project_id=self.other.project_id,
                candidate_id=candidate.candidate_id,
            )

    def test_rejected_candidate_has_no_acceptance_lineage(self):
        candidate = self.propose()
        self.candidates.reject(
            project_id=self.project.project_id,
            candidate_id=candidate.candidate_id,
        )
        with self.assertRaises(NotFoundError):
            self.candidates.get_acceptance_lineage(
                project_id=self.project.project_id,
                candidate_id=candidate.candidate_id,
            )

    def test_lineage_failure_rolls_back_entire_acceptance(self):
        candidate = self.propose()
        with sqlite3.connect(self.database) as conn:
            conn.execute("""
                CREATE TRIGGER reject_acceptance_lineage
                BEFORE INSERT ON project_memory_candidate_acceptance_lineage
                BEGIN
                    SELECT RAISE(ABORT, 'injected lineage failure');
                END
            """)
        with self.assertRaisesRegex(sqlite3.IntegrityError, "injected lineage failure"):
            self.candidates.accept(
                project_id=self.project.project_id,
                candidate_id=candidate.candidate_id,
            )
        with sqlite3.connect(self.database) as conn:
            memory_count = conn.execute(
                "SELECT COUNT(*) FROM project_memory_items WHERE project_id=?",
                (self.project.project_id,),
            ).fetchone()[0]
            link_count = conn.execute(
                "SELECT COUNT(*) FROM project_memory_source_links WHERE project_id=?",
                (self.project.project_id,),
            ).fetchone()[0]
            accepted_count = conn.execute(
                """SELECT COUNT(*) FROM project_memory_candidate_events
                   WHERE project_id=? AND candidate_id=? AND event_type='ACCEPTED'""",
                (self.project.project_id, candidate.candidate_id),
            ).fetchone()[0]
            lineage_count = conn.execute(
                """SELECT COUNT(*) FROM project_memory_candidate_acceptance_lineage
                   WHERE project_id=? AND candidate_id=?""",
                (self.project.project_id, candidate.candidate_id),
            ).fetchone()[0]
        self.assertEqual((memory_count, link_count, accepted_count, lineage_count), (0, 0, 0, 0))
        current = self.candidates.get_candidate(
            project_id=self.project.project_id, candidate_id=candidate.candidate_id
        )
        self.assertEqual(current.status, "PROPOSED")
        self.assertIsNone(current.memory_id)


if __name__ == "__main__":
    unittest.main()
