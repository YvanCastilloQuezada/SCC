"""Report-only orchestration for bounded SCC recovery.

This module prepares a deterministic operator-facing recovery plan. It does
not claim leases, inspect Cayu, mutate ledgers, or execute reconciliation.
"""
from __future__ import annotations

from dataclasses import dataclass

from .errors import ValidationError
from .recovery import RecoveryAssessment, RecoveryManager


@dataclass(frozen=True, slots=True)
class RecoveryPlan:
    """Immutable proposal for one bounded recovery page."""

    discovered: int
    eligible: int
    blocked: int
    eligible_intent_ids: tuple[str, ...]
    assessments: tuple[RecoveryAssessment, ...]
    counts: dict[str, int]


class RecoveryOrchestrator:
    """Prepare bounded recovery plans without performing recovery actions."""

    EXECUTABLE_CLASSIFICATIONS = frozenset({
        "READY_FOR_RECONCILIATION",
        "RECONCILIATION_LEASE_EXPIRED",
    })

    def __init__(self, recovery: RecoveryManager, *, max_batch_size: int = 20) -> None:
        if (isinstance(max_batch_size, bool)
                or not isinstance(max_batch_size, int)
                or not 1 <= max_batch_size <= recovery.MAX_BATCH_SIZE):
            raise ValidationError("max_batch_size must be between 1 and 100")
        if max_batch_size > recovery.max_batch_size:
            raise ValidationError(
                "orchestrator max_batch_size cannot exceed RecoveryManager limit"
            )
        self.recovery = recovery
        self.max_batch_size = max_batch_size

    def prepare(self, *, limit: int | None = None, offset: int = 0) -> RecoveryPlan:
        """Discover one page and select only states safe for fenced reconciliation.

        The result is a proposal only. A caller must separately authorize any
        future execution path; this method has no execution dependency.
        """
        page_size = self.max_batch_size if limit is None else limit
        if (isinstance(page_size, bool) or not isinstance(page_size, int)
                or not 1 <= page_size <= self.max_batch_size):
            raise ValidationError("limit must be between 1 and configured max_batch_size")
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            raise ValidationError("offset must be a non-negative integer")

        batch = self.recovery.discover(limit=page_size, offset=offset)
        eligible_ids = tuple(
            item.intent_id for item in batch.assessments
            if item.classification in self.EXECUTABLE_CLASSIFICATIONS
        )
        return RecoveryPlan(
            discovered=batch.processed,
            eligible=len(eligible_ids),
            blocked=batch.processed - len(eligible_ids),
            eligible_intent_ids=eligible_ids,
            assessments=batch.assessments,
            counts=dict(batch.counts),
        )
