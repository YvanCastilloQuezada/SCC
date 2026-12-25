"""Bounded, bytes-only readers for PDF and DOCX project documents.

No filesystem paths, URLs, archive extraction, macro execution, or external
relationship resolution are supported by this module.
"""
from __future__ import annotations

import hashlib
import io
import zipfile
from dataclasses import dataclass
from xml.etree import ElementTree

from .errors import ValidationError

MAX_DOCUMENT_BYTES = 1_000_000
MAX_DOCX_ENTRIES = 128
MAX_DOCX_EXPANDED_BYTES = 5_000_000
MAX_DOCX_COMPRESSION_RATIO = 100
MAX_DOCX_PARAGRAPHS = 5_000
MAX_PDF_PAGES = 200
MAX_EXTRACTED_CHARS = 1_000_000

DOCX_MEDIA_TYPE = (
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
)
PDF_MEDIA_TYPE = "application/pdf"
PARSER_VERSION = "document-readers-v1"


@dataclass(frozen=True, slots=True)
class ExtractedDocument:
    text: str
    media_type: str
    format: str
    byte_length: int
    content_digest: str
    paragraph_count: int
    page_count: int | None
    parser_version: str = PARSER_VERSION


class ProjectMemoryDocumentReader:
    """Extract text from bounded PDF/DOCX bytes without accessing external data."""

    def read(self, content: bytes, *, media_type: str) -> ExtractedDocument:
        if not isinstance(content, bytes):
            raise ValidationError("document reader accepts bytes only")
        if not content:
            raise ValidationError("document content cannot be empty")
        if len(content) > MAX_DOCUMENT_BYTES:
            raise ValidationError("document exceeds the 1,000,000-byte limit")
        normalized = media_type.split(";", 1)[0].strip().lower() if isinstance(media_type, str) else ""
        if normalized == DOCX_MEDIA_TYPE:
            text, paragraphs = self._read_docx(content)
            document_format, pages = "docx", None
        elif normalized == PDF_MEDIA_TYPE:
            text, pages = self._read_pdf(content)
            paragraphs = sum(1 for part in text.splitlines() if part.strip())
            document_format = "pdf"
        else:
            raise ValidationError("only application/pdf and DOCX are supported")
        if not text.strip():
            raise ValidationError("document contains no extractable text")
        if len(text) > MAX_EXTRACTED_CHARS:
            raise ValidationError("extracted document text exceeds the 1,000,000-character limit")
        return ExtractedDocument(
            text=text,
            media_type=normalized,
            format=document_format,
            byte_length=len(content),
            content_digest=hashlib.sha256(content).hexdigest(),
            paragraph_count=paragraphs,
            page_count=pages,
        )

    @staticmethod
    def _read_docx(content: bytes) -> tuple[str, int]:
        try:
            with zipfile.ZipFile(io.BytesIO(content), "r") as archive:
                infos = archive.infolist()
                if len(infos) > MAX_DOCX_ENTRIES:
                    raise ValidationError("DOCX archive contains too many entries")
                expanded = 0
                for info in infos:
                    if info.flag_bits & 0x1:
                        raise ValidationError("encrypted DOCX archives are not supported")
                    if info.is_dir():
                        continue
                    expanded += info.file_size
                    if expanded > MAX_DOCX_EXPANDED_BYTES:
                        raise ValidationError("DOCX expanded content exceeds the 5,000,000-byte limit")
                    if info.file_size and (
                        info.compress_size == 0
                        or info.file_size > info.compress_size * MAX_DOCX_COMPRESSION_RATIO
                    ):
                        raise ValidationError("DOCX compression ratio exceeds the safety limit")
                names = set(archive.namelist())
                if "[Content_Types].xml" not in names or "word/document.xml" not in names:
                    raise ValidationError("ZIP package is not a valid DOCX document")
                xml_info = archive.getinfo("word/document.xml")
                if xml_info.file_size > MAX_DOCX_EXPANDED_BYTES:
                    raise ValidationError("DOCX document XML is too large")
                xml_bytes = archive.read("word/document.xml")
        except ValidationError:
            raise
        except (zipfile.BadZipFile, KeyError, OSError, RuntimeError) as exc:
            raise ValidationError("malformed or unreadable DOCX document") from exc

        if b"<!DOCTYPE" in xml_bytes.upper() or b"<!ENTITY" in xml_bytes.upper():
            raise ValidationError("DOCX XML declarations and entities are not supported")
        try:
            root = ElementTree.fromstring(xml_bytes)
        except ElementTree.ParseError as exc:
            raise ValidationError("DOCX document XML is malformed") from exc

        paragraphs: list[str] = []
        for paragraph in root.iter("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}p"):
            pieces = []
            for node in paragraph.iter():
                if node.tag in {
                    "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}t",
                    "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}delText",
                } and node.text:
                    pieces.append(node.text)
                elif node.tag == "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}tab":
                    pieces.append("\t")
                elif node.tag in {
                    "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}br",
                    "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}cr",
                }:
                    pieces.append("\n")
            value = "".join(pieces).strip()
            if value:
                paragraphs.append(value)
                if len(paragraphs) > MAX_DOCX_PARAGRAPHS:
                    raise ValidationError("DOCX contains more than 5,000 paragraphs")
        return "\n\n".join(paragraphs), len(paragraphs)

    @staticmethod
    def _read_pdf(content: bytes) -> tuple[str, int]:
        if not content.startswith(b"%PDF-"):
            raise ValidationError("PDF signature is missing")
        try:
            from pypdf import PdfReader
        except ImportError as exc:
            raise ValidationError(
                "PDF support is optional; install SCC with: pip install -e '.[documents]'"
            ) from exc
        try:
            reader = PdfReader(io.BytesIO(content), strict=True)
            if reader.is_encrypted:
                raise ValidationError("encrypted PDF documents are not supported")
            pages = len(reader.pages)
            if pages > MAX_PDF_PAGES:
                raise ValidationError("PDF exceeds the 200-page limit")
            extracted: list[str] = []
            total = 0
            for page in reader.pages:
                value = page.extract_text() or ""
                total += len(value)
                if total > MAX_EXTRACTED_CHARS:
                    raise ValidationError("extracted PDF text exceeds the 1,000,000-character limit")
                if value.strip():
                    extracted.append(value.strip())
            return "\n\n".join(extracted), pages
        except ValidationError:
            raise
        except Exception as exc:
            raise ValidationError("malformed or unreadable PDF document") from exc
