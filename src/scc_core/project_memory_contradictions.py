"""Conservative, read-only detection of explicit textual polarity conflicts.

This is not semantic contradiction detection. It only flags narrowly defined
opposition markers over otherwise identical normalized propositions. Results
are review signals; this module never mutates memory or candidate state.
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
_NEGATION_MARKERS = (
    re.compile(r"^(?P<prefix>.*?)\bno\s+(?P<claim>.+)$", re.IGNORECASE),
    re.compile(r"^(?P<prefix>.*?)\bdoes\s+not\s+(?P<claim>.+)$", re.IGNORECASE),
    re.compile(r"^(?P<prefix>.*?)\bdo\s+not\s+(?P<claim>.+)$", re.IGNORECASE),
    re.compile(r"^(?P<prefix>.*?)\bis\s+not\s+(?P<claim>.+)$", re.IGNORECASE),
    re.compile(r"^(?P<prefix>.*?)(?<!does )(?<!do )(?<!is )\bnot\s+(?P<claim>.+)$", re.IGNORECASE),
    re.compile(r"^(?P<prefix>.*?)\bnever\s+(?P<claim>.+)$", re.IGNORECASE),
)
# These terms can make two statements contextually different. The first
# release abstains instead of guessing whether their scopes overlap.
_CONTEXT_MARKERS = re.compile(
    r"\b(?:antes|después|despues|actualmente|anteriormente|"
    r"desde|hasta|durante|cuando|mientras|si|en caso de|"
    r"before|after|currently|previously|since|until|during|"
    r"when|while|if|unless|version|versión|versiones|versions)\b",
    re.IGNORECASE,
)
# Quoted statements and lexical double-negation constructions are outside
# the narrow polarity rule. Abstain rather than infer their asserted meaning.
_AMBIGUOUS_SCOPE_MARKERS = re.compile(
    r"""(?:["“‘].+?["”’]|
    \bno\s+(?:deja|dejan|dejó|dejaron)\s+de\b|
    \bnot\s+(?:uncommon|impossible|unlikely|without)\b)""",
    re.IGNORECASE | re.VERBOSE,
)
_TOKEN_RE = re.compile(r"[^\W_]+", re.UNICODE)


@dataclass(frozen=True, slots=True)
class ProjectMemoryContradictionFinding:
    """A narrowly scoped polarity-conflict signal for human review."""

    project_id: str
    relation: str
    left_type: str
    left_id: str
    right_type: str
    right_id: str
    proposition: str
    confidence: str = "EXPLICIT_POLARITY_ONLY"


class ProjectMemoryContradictionDetector:
    """Detect only exact-proposition opposition with explicit negation markers."""

    VERSION = "explicit-polarity-detector-v1"

    @staticmethod
    def _normalize(content: str) -> str:
        if not isinstance(content, str):
            raise ValidationError("contradiction screening content must be text")
        value = unicodedata.normalize("NFKC", content).casefold()
        return " ".join(value.split()).strip(" .,:;!?¡¿")

    @classmethod
    def _proposition(cls, content: str) -> tuple[str, bool] | None:
        normalized = cls._normalize(content)
        if (
            not normalized
            or _CONTEXT_MARKERS.search(normalized)
            or _AMBIGUOUS_SCOPE_MARKERS.search(normalized)
        ):
            return None

        matches = [pattern.search(normalized) for pattern in _NEGATION_MARKERS]
        matches = [match for match in matches if match is not None]
        if len(matches) > 1:
            return None
        if matches:
            match = matches[0]
            proposition = cls._normalize(
                f"{match.group('prefix')} {match.group('claim')}"
            )
            if not proposition:
                return None
            return proposition, True
        return normalized, False

    @classmethod
    def classify_pair(
        cls, *, left_content: str, right_content: str,
        left_category: str, right_category: str,
    ) -> str:
        """Classify one already-scoped pair for reproducible evaluation.

        Returns CONFLICT, NO_CONFLICT, or ABSTAIN. ABSTAIN is reserved for
        claims this deliberately narrow detector cannot safely interpret.
        """
        left = cls._proposition(left_content)
        right = cls._proposition(right_content)
        if left is None or right is None:
            return "ABSTAIN"

        left_proposition, left_negated = left
        right_proposition, right_negated = right
        if (
            len(_TOKEN_RE.findall(left_proposition)) < 3
            or len(_TOKEN_RE.findall(right_proposition)) < 3
        ):
            return "ABSTAIN"
        if left_category != right_category:
            return "NO_CONFLICT"
        if left_proposition != right_proposition:
            return "NO_CONFLICT"
        if left_negated == right_negated:
            return "NO_CONFLICT"
        return "CONFLICT"

    def detect(
        self,
        *,
        project_id: str,
        candidates: Iterable[ProjectMemoryCandidate] = (),
        memories: Iterable[ProjectMemoryItem] = (),
    ) -> list[ProjectMemoryContradictionFinding]:
        if not isinstance(project_id, str) or not project_id.strip():
            raise ValidationError("project_id must be a non-empty string")
        project = project_id.strip()

        records: list[tuple[str, str, str, str]] = []
        for candidate in candidates:
            if candidate.project_id == project and candidate.status == "PROPOSED":
                records.append((
                    "CANDIDATE", candidate.candidate_id,
                    candidate.category, candidate.content,
                ))

        scoped_memories = [item for item in memories if item.project_id == project]
        superseded_ids = {
            item.supersedes_memory_id for item in scoped_memories
            if item.supersedes_memory_id is not None
        }
        for item in scoped_memories:
            if item.memory_id not in superseded_ids:
                records.append(("MEMORY", item.memory_id, item.category, item.content))

        if len(records) > _MAX_RECORDS:
            raise ValidationError("contradiction screening is limited to 2,000 records per run")

        prepared = []
        for record_type, record_id, category, content in records:
            parsed = self._proposition(content)
            if parsed is None:
                continue
            proposition, is_negated = parsed
            tokens = _TOKEN_RE.findall(proposition)
            # Short propositions are too ambiguous for this rule-based detector.
            if len(tokens) < 3:
                continue
            prepared.append((
                record_type, record_id, category, proposition, is_negated
            ))

        findings: list[ProjectMemoryContradictionFinding] = []
        for left, right in combinations(prepared, 2):
            left_type, left_id, left_category, left_prop, left_negated = left
            right_type, right_id, right_category, right_prop, right_negated = right
            if left_type == right_type and left_id == right_id:
                continue
            if left_category != right_category or left_prop != right_prop:
                continue
            if left_negated == right_negated:
                continue

            findings.append(ProjectMemoryContradictionFinding(
                project_id=project,
                relation="POSSIBLE_EXPLICIT_POLARITY_CONFLICT",
                left_type=left_type,
                left_id=left_id,
                right_type=right_type,
                right_id=right_id,
                proposition=left_prop,
            ))

        return sorted(
            findings,
            key=lambda item: (
                item.left_type, item.left_id, item.right_type, item.right_id,
            ),
        )
