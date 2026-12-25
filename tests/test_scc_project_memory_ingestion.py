from __future__ import annotations

import hashlib
import sqlite3
import tempfile
import unittest
from pathlib import Path

from scc_core.errors import NotFoundError, ValidationError
from scc_core.project_memory import ProjectMemoryStore
from scc_core.project_memory_candidates import ProjectMemoryCandidateStore
from scc_core.project_memory_ingestion import ProjectMemoryIngestionService
from scc_core.project_memory_sources import ProjectMemorySourceStore
from scc_core.store import SQLiteStore


class ProjectMemoryIngestionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.database = Path(self.temp.name) / "scc.sqlite3"
        self.core = SQLiteStore(self.database)
        self.project = self.core.create_project("Ingestion project")
        self.memory = ProjectMemoryStore(self.database)
        self.sources = ProjectMemorySourceStore(self.database)
        self.candidates = ProjectMemoryCandidateStore(self.database)
        self.ingestion = ProjectMemoryIngestionService(
            self.sources, self.candidates
        )

    def tearDown(self):
        self.temp.cleanup()

    def ingest(self, **overrides):
        values = {
            "project_id": self.project.project_id,
            "source_ref": "docs/brief.md",
            "title": "Project brief",
            "content": "Objetivo principal.\n\nRestricción de accesibilidad.",
            "media_type": "text/markdown",
        }
        values.update(overrides)
        return self.ingestion.ingest_text_document(**values)

    def test_ingestion_hashes_exact_utf8_bytes_and_registers_source(self):
        raw = "Línea uno.\n\nLínea dos.".encode("utf-8")
        result = self.ingest(content=raw)
        self.assertEqual(result.content_digest, hashlib.sha256(raw).hexdigest())
        self.assertEqual(result.source.content_digest, result.content_digest)
        self.assertEqual(result.byte_length, len(raw))
        self.assertEqual(result.source.source_type, "DOCUMENT")
        self.assertEqual(result.source.media_type, "text/markdown")

    def test_paragraphs_become_unclassified_note_candidates(self):
        result = self.ingest()
        self.assertEqual(len(result.candidates), 2)
        self.assertEqual([item.category for item in result.candidates], ["NOTE", "CONSTRAINT"])
        self.assertTrue(all(item.status == "PROPOSED" for item in result.candidates))
        self.assertEqual(
            [item.content for item in result.candidates],
            ["Objetivo principal.", "Restricción de accesibilidad."],
        )
        self.assertEqual(self.memory.search_memory(project_id=self.project.project_id), [])


    def test_structured_extraction_persists_immutable_evidence_for_each_candidate(self):
        source_text = (
            "Objetivo general del proyecto.\n\n"
            "Restricción: no ejecutar acciones sin aprobación."
        )
        result = self.ingest(content=source_text)
        self.assertEqual(
            [candidate.category for candidate in result.candidates],
            ["NOTE", "CONSTRAINT"],
        )
        for candidate in result.candidates:
            evidence = self.candidates.list_candidate_evidence(
                project_id=self.project.project_id,
                candidate_id=candidate.candidate_id,
            )
            self.assertEqual(len(evidence), 1)
            self.assertEqual(evidence[0].evidence_text, candidate.content)
            expected_start = source_text.index(candidate.content)
            self.assertEqual(evidence[0].start_offset, expected_start)
            self.assertEqual(
                evidence[0].end_offset, expected_start + len(candidate.content)
            )
            self.assertEqual(evidence[0].coordinate_space, "document_text_chars")
            self.assertEqual(
                source_text[evidence[0].start_offset:evidence[0].end_offset],
                candidate.content,
            )
            self.assertEqual(evidence[0].extractor_version, "rule-extractor-v1")
        self.assertTrue(all(c.status == "PROPOSED" for c in result.candidates))
        self.assertEqual(self.memory.search_memory(project_id=self.project.project_id), [])

    def test_same_content_revision_reuses_source_but_stages_review_candidates(self):
        first = self.ingest()
        second = self.ingest()
        self.assertEqual(first.source.source_id, second.source.source_id)
        self.assertEqual(first.content_digest, second.content_digest)
        self.assertEqual(first.ingestion_id, second.ingestion_id)
        self.assertFalse(first.reused)
        self.assertTrue(second.reused)
        self.assertEqual(
            [item.candidate_id for item in first.candidates],
            [item.candidate_id for item in second.candidates],
        )
        self.assertEqual(len(self.candidates.list_candidates(
            project_id=self.project.project_id
        )), 2)
        self.assertEqual(len(self.sources.list_sources(project_id=self.project.project_id)), 1)

    def test_changed_content_creates_a_new_source_revision(self):
        first = self.ingest()
        second = self.ingest(content="Contenido actualizado.")
        self.assertNotEqual(first.source.source_id, second.source.source_id)
        self.assertNotEqual(first.content_digest, second.content_digest)
        self.assertEqual(len(self.sources.list_sources(project_id=self.project.project_id)), 2)

    def test_docx_ingestion_hashes_original_binary_and_is_idempotent(self):
        import io
        import zipfile
        from scc_core.document_readers import DOCX_MEDIA_TYPE

        output = io.BytesIO()
        xml = """<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
        <w:body><w:p><w:r><w:t>Objetivo del proyecto.</w:t></w:r></w:p>
        <w:p><w:r><w:t>Condición de accesibilidad.</w:t></w:r></w:p></w:body></w:document>""".encode("utf-8")
        with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("[Content_Types].xml", b"<Types/>")
            archive.writestr("word/document.xml", xml)
        raw = output.getvalue()
        first = self.ingestion.ingest_document(
            project_id=self.project.project_id,
            source_ref="docs/brief.docx",
            title="DOCX brief",
            content=raw,
            media_type=DOCX_MEDIA_TYPE,
        )
        replay = self.ingestion.ingest_document(
            project_id=self.project.project_id,
            source_ref="docs/brief.docx",
            title="DOCX brief",
            content=raw,
            media_type=DOCX_MEDIA_TYPE,
        )
        self.assertEqual(first.content_digest, hashlib.sha256(raw).hexdigest())
        self.assertEqual(first.source.content_digest, first.content_digest)
        self.assertEqual(first.source.media_type, DOCX_MEDIA_TYPE)
        self.assertEqual([item.content for item in first.candidates], [
            "Objetivo del proyecto.", "Condición de accesibilidad."
        ])
        self.assertTrue(all(item.status == "PROPOSED" for item in first.candidates))
        self.assertFalse(first.reused)
        self.assertTrue(replay.reused)
        self.assertEqual(first.ingestion_id, replay.ingestion_id)
        self.assertEqual(
            [item.candidate_id for item in first.candidates],
            [item.candidate_id for item in replay.candidates],
        )

    def test_binary_ingestion_rejects_url_or_path_inputs(self):
        from scc_core.document_readers import DOCX_MEDIA_TYPE
        with self.assertRaises(ValidationError):
            self.ingestion.ingest_document(
                project_id=self.project.project_id,
                source_ref="docs/brief.docx",
                title="DOCX brief",
                content="https://example.invalid/brief.docx",
                media_type=DOCX_MEDIA_TYPE,
            )

    def test_invalid_encoding_binary_and_unsupported_media_are_rejected(self):
        for content in (b"\xff", b"binary\x00payload"):
            with self.subTest(content=content), self.assertRaises(ValidationError):
                self.ingest(content=content)
        with self.assertRaises(ValidationError):
            self.ingest(media_type="application/pdf")

    def test_empty_oversized_and_non_text_inputs_are_rejected(self):
        for content in ("", b"", b"x" * 1_000_001, None):
            with self.subTest(content_type=type(content).__name__), self.assertRaises(ValidationError):
                self.ingest(content=content)

    def test_empty_document_and_too_many_paragraphs_are_rejected(self):
        with self.assertRaises(ValidationError):
            self.ingest(content=" \n\n ")
        with self.assertRaises(ValidationError):
            self.ingest(content="\n\n".join(["x"] * 1_001))

    def test_long_paragraph_is_split_within_candidate_limit(self):
        source_text = "a" * 20_050
        result = self.ingest(content=source_text)
        self.assertEqual(len(result.candidates), 2)
        self.assertTrue(all(len(item.content) <= 20_000 for item in result.candidates))
        self.assertEqual(
            [item.content for item in result.candidates],
            [source_text[:20_000], source_text[20_000:]],
        )
        for candidate in result.candidates:
            evidence = self.candidates.list_candidate_evidence(
                project_id=self.project.project_id,
                candidate_id=candidate.candidate_id,
            )[0]
            self.assertEqual(
                source_text[evidence.start_offset:evidence.end_offset],
                candidate.content,
            )
            self.assertEqual(evidence.coordinate_space, "document_text_chars")



    def test_replay_returns_current_review_state_without_creating_duplicates(self):
        first = self.ingest()
        accepted = self.candidates.accept(
            project_id=self.project.project_id,
            candidate_id=first.candidates[0].candidate_id,
            review_note="Reviewed and accepted",
        )
        replay = self.ingest()
        self.assertTrue(replay.reused)
        self.assertEqual(replay.ingestion_id, first.ingestion_id)
        self.assertEqual(replay.candidates[0].status, "ACCEPTED")
        self.assertEqual(replay.candidates[0].memory_id, accepted.memory_id)
        self.assertEqual(len(self.candidates.list_candidates(
            project_id=self.project.project_id
        )), 2)
        self.assertEqual(len(self.memory.search_memory(
            project_id=self.project.project_id
        )), 1)

    def test_failed_candidate_write_rolls_back_source_candidates_and_receipt(self):
        with sqlite3.connect(self.database) as conn:
            conn.execute("""
                CREATE TRIGGER reject_ingestion_candidate
                BEFORE INSERT ON project_memory_candidates
                BEGIN
                    SELECT RAISE(ABORT, 'injected candidate write failure');
                END
            """)
        with self.assertRaises(sqlite3.IntegrityError):
            self.ingest()
        with sqlite3.connect(self.database) as conn:
            source_count = conn.execute(
                "SELECT COUNT(*) FROM project_memory_sources WHERE project_id=?",
                (self.project.project_id,),
            ).fetchone()[0]
            candidate_count = conn.execute(
                "SELECT COUNT(*) FROM project_memory_candidates WHERE project_id=?",
                (self.project.project_id,),
            ).fetchone()[0]
            receipt_count = conn.execute(
                "SELECT COUNT(*) FROM project_memory_ingestion_runs WHERE project_id=?",
                (self.project.project_id,),
            ).fetchone()[0]
            evidence_count = conn.execute(
                "SELECT COUNT(*) FROM project_memory_candidate_evidence WHERE project_id=?",
                (self.project.project_id,),
            ).fetchone()[0]
        self.assertEqual((source_count, candidate_count, receipt_count, evidence_count), (0, 0, 0, 0))

    def test_ingestion_requires_stores_on_same_file_database(self):
        other_db = Path(self.temp.name) / "other.sqlite3"
        other_core = SQLiteStore(other_db)
        other_core.create_project("Other project")
        ProjectMemoryStore(other_db)
        other_sources = ProjectMemorySourceStore(other_db)
        # Deliberately combine stores backed by different SQLite files.
        with self.assertRaises(ValidationError):
            ProjectMemoryIngestionService(other_sources, self.candidates)

    def test_invalid_project_does_not_register_a_source(self):
        with self.assertRaises(NotFoundError):
            self.ingest(project_id="missing-project")
        self.assertEqual(self.sources.list_sources(project_id=self.project.project_id), [])


if __name__ == "__main__":
    unittest.main()
