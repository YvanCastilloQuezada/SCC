from __future__ import annotations

import io
import unittest
import zipfile

from scc_core.document_readers import DOCX_MEDIA_TYPE, PDF_MEDIA_TYPE, ProjectMemoryDocumentReader
from scc_core.errors import ValidationError


def make_docx(xml: bytes | None = None) -> bytes:
    document = xml or """<?xml version="1.0" encoding="UTF-8"?>
    <w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
      <w:body>
        <w:p><w:r><w:t>Objetivo urbano.</w:t></w:r></w:p>
        <w:p><w:r><w:t>Restricción ambiental.</w:t></w:r></w:p>
      </w:body>
    </w:document>""".encode("utf-8")
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", b"<Types/>")
        archive.writestr("word/document.xml", document)
    return output.getvalue()


class ProjectMemoryDocumentReaderTests(unittest.TestCase):
    def setUp(self):
        self.reader = ProjectMemoryDocumentReader()

    def test_docx_extracts_paragraphs_and_preserves_original_digest(self):
        import hashlib
        raw = make_docx()
        result = self.reader.read(raw, media_type=DOCX_MEDIA_TYPE)
        self.assertEqual(result.text, "Objetivo urbano.\n\nRestricción ambiental.")
        self.assertEqual(result.paragraph_count, 2)
        self.assertEqual(result.byte_length, len(raw))
        self.assertEqual(result.content_digest, hashlib.sha256(raw).hexdigest())
        self.assertEqual(result.format, "docx")

    def test_docx_rejects_invalid_zip_and_missing_document_parts(self):
        with self.assertRaises(ValidationError):
            self.reader.read(b"not a zip", media_type=DOCX_MEDIA_TYPE)
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w") as archive:
            archive.writestr("[Content_Types].xml", b"<Types/>")
        with self.assertRaises(ValidationError):
            self.reader.read(output.getvalue(), media_type=DOCX_MEDIA_TYPE)

    def test_docx_rejects_malformed_document_xml(self):
        with self.assertRaises(ValidationError):
            self.reader.read(make_docx(b"<broken"), media_type=DOCX_MEDIA_TYPE)

    def test_docx_rejects_archive_with_excessive_entry_count(self):
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w") as archive:
            archive.writestr("[Content_Types].xml", b"<Types/>")
            archive.writestr("word/document.xml", b"<root/>")
            for index in range(128):
                archive.writestr(f"extra/{index}.txt", b"x")
        with self.assertRaises(ValidationError):
            self.reader.read(output.getvalue(), media_type=DOCX_MEDIA_TYPE)

    def test_reader_accepts_bytes_only_and_known_media_types(self):
        with self.assertRaises(ValidationError):
            self.reader.read("document bytes", media_type=DOCX_MEDIA_TYPE)
        with self.assertRaises(ValidationError):
            self.reader.read(make_docx(), media_type="text/plain")
        with self.assertRaises(ValidationError):
            self.reader.read(b"", media_type=DOCX_MEDIA_TYPE)

    def test_pdf_signature_is_checked_before_optional_parser(self):
        with self.assertRaises(ValidationError):
            self.reader.read(b"not a pdf", media_type=PDF_MEDIA_TYPE)


if __name__ == "__main__":
    unittest.main()
