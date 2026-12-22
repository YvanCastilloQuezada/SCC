"""Deterministic, read-only duplicate screening for project memory.

Exact matches are based on conservative text normalization. Possible textual
overlaps use token-set Jaccard similarity; they are review signals, not semantic
equivalence claims. This module never mutates memory or candidate state.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from itertools import combinations
from typing import Iterable

from .errors import ValidationError
from .project_memory import ProjectMemoryItem
from .project_memory_candidates import ProjectMemoryCandidate

_MAX_RECORDS = 2_000
_MIN_TOKENS_FOR_OVERLAP = 5
_DEFAULT_SIMILARITY_THRESHOLD = 0.85
_TOKEN_RE = re.compile(r"[^\W_]+", re.UNICODE)


@dataclass(frozen=True, slots=True)
class ProjectMemoryDuplicateFinding:
    """A review signal linking two records in the same project."""

    project_id: str
    relation: str
    left_type: str
    left_id: str
    right_type: str
    right_id: str
    similarity: float


class ProjectMemoryDuplicateDetector:
    """Find exact normalized duplicates and high textual overlap without writes."""

    VERSION = "text-duplicate-detector-v1"

    def __init__(self, *, similarity_threshold: float = _DEFAULT_SIMILARITY_THRESHOLD):
        if (
            isinstance(similarity_threshold, bool)
            or not isinstance(similarity_threshold, (int, float))
            or not 0.0 < similarity_threshold <= 1.0
        ):
            raise ValidationError("similarity_threshold must be greater than 0 and at most 1")
        self.similarity_threshold = float(similarity_threshold)

    @staticmethod
    def normalize(content: str) -> str:
        """Normalize Unicode form, case, and whitespace; preserve punctuation."""
        if not isinstance(content, str):
            raise ValidationError("duplicate screening content must be text")
        return " ".join(unicodedata.normalize("NFKC", content).casefold().split())

    @staticmethod
    def _tokens(normalized: str) -> frozenset[str]:
        return frozenset(_TOKEN_RE.findall(normalized))

    def detect(
        self,
        *,
        project_id: str,
        candidates: Iterable[ProjectMemoryCandidate] = (),
        memories: Iterable[ProjectMemoryItem] = (),
    ) -> list[ProjectMemoryDuplicateFinding]:
        if not isinstance(project_id, str) or not project_id.strip():
            raise ValidationError("project_id must be a non-empty string")
        project = project_id.strip()

        records: list[tuple[str, str, str, str]] = []
        for candidate in candidates:
            if candidate.project_id != project or candidate.status != "PROPOSED":
                continue
            records.append(("CANDIDATE", candidate.candidate_id, candidate.category, candidate.content))
        scoped_memories = [memory for memory in memories if memory.project_id == project]
        superseded_ids = {
            memory.supersedes_memory_id
            for memory in scoped_memories
            if memory.supersedes_memory_id is not None
        }
        for memory in scoped_memories:
            if memory.memory_id in superseded_ids:
                continue
            records.append(("MEMORY", memory.memory_id, memory.category, memory.content))

        if len(records) > _MAX_RECORDS:
            raise ValidationError("duplicate screening is limited to 2,000 records per run")

        prepared = []
        for record_type, record_id, category, content in records:
            normalized = self.normalize(content)
            if not normalized:
                continue
            prepared.append((
                record_type, record_id, category, normalized, self._tokens(normalized)
            ))

        findings: list[ProjectMemoryDuplicateFinding] = []
        for left, right in combinations(prepared, 2):
            left_type, left_id, left_category, left_text, left_tokens = left
            right_type, right_id, right_category, right_text, right_tokens = right
            if left_type == right_type and left_id == right_id:
                continue

            if left_text == right_text:
                findings.append(ProjectMemoryDuplicateFinding(
                    project_id=project, relation="EXACT_NORMALIZED_DUPLICATE",
                    left_type=left_type, left_id=left_id,
                    right_type=right_type, right_id=right_id, similarity=1.0,
                ))
                continue

            # Similarity is only a review hint. Require the same category and
            # enough distinct tokens to reduce noisy matches on short statements.
            if left_category != right_category:
                continue
            if (
                len(left_tokens) < _MIN_TOKENS_FOR_OVERLAP
                or len(right_tokens) < _MIN_TOKENS_FOR_OVERLAP
            ):
                continue
            union = left_tokens | right_tokens
            if not union:
                continue
            score = len(left_tokens & right_tokens) / len(union)
            if score >= self.similarity_threshold:
                findings.append(ProjectMemoryDuplicateFinding(
                    project_id=project, relation="POSSIBLE_TEXTUAL_DUPLICATE",
                    left_type=left_type, left_id=left_id,
                    right_type=right_type, right_id=right_id,
                    similarity=round(score, 6),
                ))

        return sorted(
            findings,
            key=lambda item: (
                item.relation, item.left_type, item.left_id,
                item.right_type, item.right_id,
            ),
        )
