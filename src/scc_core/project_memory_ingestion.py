"""Controlled text-document ingestion for project memory.

The service stores source metadata and creates reviewable NOTE candidates.
It never writes accepted memory, classifies claims, calls a model, or executes
runtime actions. Input bytes are hashed before UTF-8 decoding.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

from .errors import ValidationError
from .project_memory_candidates import (
    ProjectMemoryCandidate,
    ProjectMemoryCandidateStore,
)
from .project_memory_sources import ProjectMemorySource, ProjectMemorySourceStore

_MAX_DOCUMENT_BYTES = 1_000_000
_MAX_CANDIDATES = 1_000
_MAX_CANDIDATE_CHARS = 20_000
_ALLOWED_MEDIA_TYPES = frozenset({
    "text/plain", "text/markdown", "text/csv",
})


@dataclass(frozen=True, slots=True)
class ProjectMemoryIngestionResult:
    source: ProjectMemorySource
    content_digest: str
    byte_length: int
    candidates: tuple[ProjectMemoryCandidate, ...]


class ProjectMemoryIngestionService:
    """Receive bounded UTF-8 documents and stage their paragraphs for review.

    The source registry is authoritative for provenance. Every candidate is
    an unclassified NOTE excerpt, not an asserted fact or accepted memory.
    """

    def __init__(
        self,
        sources: ProjectMemorySourceStore,
        candidates: ProjectMemoryCandidateStore,
    ) -> None:
        self.sources = sources
        self.candidates = candidates

    @staticmethod
    def _document_bytes(content: str | bytes) -> bytes:
        if isinstance(content, str):
            try:
                raw = content.encode("utf-8", errors="strict")
            except UnicodeEncodeError as exc:
                raise ValidationError("document text must be valid UTF-8") from exc
        elif isinstance(content, bytes):
            raw = content
        else:
            raise ValidationError("document content must be str or bytes")

        if not raw:
            raise ValidationError("document content cannot be empty")
        if len(raw) > _MAX_DOCUMENT_BYTES:
            raise ValidationError("document exceeds the 1,000,000-byte limit")
        if b"\x00" in raw:
            raise ValidationError("binary or NUL-containing documents are not supported")
        return raw

    @staticmethod
    def _extract_paragraphs(text: str) -> list[str]:
        # Deterministic segmentation only: no semantic classification.
        paragraphs = [part.strip() for part in text.replace("\r\n", "\n").replace("\r", "\n").split("\n\n")]
        paragraphs = [part for part in paragraphs if part]
        chunks: list[str] = []
        for paragraph in paragraphs:
            while len(paragraph) > _MAX_CANDIDATE_CHARS:
                boundary = paragraph.rfind(" ", 0, _MAX_CANDIDATE_CHARS + 1)
                if boundary < 1:
                    boundary = _MAX_CANDIDATE_CHARS
                chunks.append(paragraph[:boundary].strip())
                paragraph = paragraph[boundary:].strip()
            if paragraph:
                chunks.append(paragraph)
        if len(chunks) > _MAX_CANDIDATES:
            raise ValidationError("document produces more than 1,000 candidate excerpts")
        return chunks

    def ingest_text_document(
        self,
        *,
        project_id: str,
        source_ref: str,
        title: str,
        content: str | bytes,
        media_type: str = "text/plain",
    ) -> ProjectMemoryIngestionResult:
        if not isinstance(media_type, str):
            raise ValidationError("media_type must be a supported text media type")
        normalized_media_type = media_type.split(";", 1)[0].strip().lower()
        if normalized_media_type not in _ALLOWED_MEDIA_TYPES:
            raise ValidationError("unsupported media_type; supported: text/plain, text/markdown, text/csv")

        raw = self._document_bytes(content)
        digest = hashlib.sha256(raw).hexdigest()
        try:
            decoded = raw.decode("utf-8", errors="strict")
        except UnicodeDecodeError as exc:
            raise ValidationError("document must be UTF-8 encoded") from exc

        excerpts = self._extract_paragraphs(decoded)
        if not excerpts:
            raise ValidationError("document contains no non-empty paragraphs")

        source = self.sources.register_source(
            project_id=project_id,
            source_type="DOCUMENT",
            source_ref=source_ref,
            title=title,
            content_digest=digest,
            media_type=normalized_media_type,
        )

        staged: list[ProjectMemoryCandidate] = []
        for excerpt in excerpts:
            staged.append(self.candidates.propose(
                project_id=project_id,
                source_id=source.source_id,
                category="NOTE",
                content=excerpt,
            ))

        return ProjectMemoryIngestionResult(
            source=source,
            content_digest=digest,
            byte_length=len(raw),
            candidates=tuple(staged),
        )
