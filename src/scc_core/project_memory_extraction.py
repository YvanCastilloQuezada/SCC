"""Conservative, deterministic extraction of structured memory proposals.

This is an auditable baseline, not an LLM or a semantic-understanding claim.
Every result preserves its exact source span and remains a proposal for human
review. Ambiguous text falls back to NOTE.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from .errors import ValidationError

_MAX_TEXT_CHARS = 1_000_000
_MAX_PARAGRAPHS = 1_000
_MAX_PROPOSAL_CHARS = 20_000

# Explicit linguistic signals only. Broad predicates such as "is/has" are
# intentionally excluded because they create excessive false positives.
_RULES: tuple[tuple[str, str, tuple[re.Pattern[str], ...]], ...] = (
    (
        "DECISION",
        "decision-explicit-v1",
        (
            re.compile(r"\b(?:se decidió|se decidio|se acuerda|queda aprobado|"
                       r"decisión tomada|decision tomada|hemos decidido|"
                       r"decidimos|se determina)\b", re.IGNORECASE),
            re.compile(r"\b(?:decision|decided|we decided|it was agreed|"
                       r"agreed that|approved decision)\b", re.IGNORECASE),
        ),
    ),
    (
        "CONSTRAINT",
        "constraint-explicit-v1",
        (
            re.compile(r"\b(?:restricción|restriccion|limitación|limitacion|"
                       r"no debe|debe cumplir|es obligatorio|obligatorio|"
                       r"prohibido|requisito obligatorio|condición obligatoria)\b",
                       re.IGNORECASE),
            re.compile(r"\b(?:must not|must|shall not|shall|required|"
                       r"mandatory|constraint|prohibited|not allowed)\b",
                       re.IGNORECASE),
        ),
    ),
    (
        "FACT",
        "fact-explicit-v1",
        (
            re.compile(r"^\s*(?:hecho|dato verificado|hecho verificado|"
                       r"fact|verified fact|dato):", re.IGNORECASE),
        ),
    ),
)


@dataclass(frozen=True, slots=True)
class StructuredMemoryProposal:
    """A typed proposal with exact evidence coordinates; never accepted memory."""

    category: str
    content: str
    evidence_text: str
    start_offset: int
    end_offset: int
    rule_id: str
    extractor_version: str = "rule-extractor-v1"
    requires_human_review: bool = True


class RuleBasedProjectMemoryExtractor:
    """Classify only paragraphs carrying explicit, auditable language signals."""

    VERSION = "rule-extractor-v1"

    def extract(self, text: str) -> tuple[StructuredMemoryProposal, ...]:
        if not isinstance(text, str):
            raise ValidationError("extraction input must be text")
        if not text.strip():
            raise ValidationError("extraction input cannot be empty")
        if len(text) > _MAX_TEXT_CHARS:
            raise ValidationError("extraction input exceeds the 1,000,000-character limit")

        spans = self._paragraph_spans(text)
        if len(spans) > _MAX_PARAGRAPHS:
            raise ValidationError("extraction input exceeds 1,000 paragraphs")

        proposals: list[StructuredMemoryProposal] = []
        for start, end in spans:
            content = text[start:end].strip()
            if not content:
                continue
            if len(content) > _MAX_PROPOSAL_CHARS:
                # Keep the evidence intact; do not silently truncate a claim.
                raise ValidationError("paragraph exceeds the 20,000-character proposal limit")
            category, rule_id = self._classify(content)
            proposals.append(
                StructuredMemoryProposal(
                    category=category,
                    content=content,
                    evidence_text=content,
                    start_offset=start,
                    end_offset=end,
                    rule_id=rule_id,
                )
            )
        return tuple(proposals)

    @staticmethod
    def _paragraph_spans(text: str) -> list[tuple[int, int]]:
        spans: list[tuple[int, int]] = []
        for match in re.finditer(r"\S(?:.*?\S)?(?=\n\s*\n|\Z)", text, re.DOTALL):
            spans.append((match.start(), match.end()))
        return spans

    @staticmethod
    def _classify(content: str) -> tuple[str, str]:
        # Precedence is deliberate: explicit decisions and constraints should
        # not be downgraded to a generic fact merely because they contain labels.
        for category, rule_id, patterns in _RULES:
            if any(pattern.search(content) for pattern in patterns):
                return category, rule_id
        return "NOTE", "fallback-unclassified-v1"
