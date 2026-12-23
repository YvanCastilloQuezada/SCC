"""Bounded, sequential reconciliation batch runner.

This is an explicitly invoked worker primitive, not a daemon or scheduler.
It accepts a caller-selected finite set of intent IDs and never dispatches work.
"""
from __future__ import annotations

from dataclasses import dataclass
from itertools import islice
from typing import Iterable

from .errors import SCCError, ValidationError
from .reconciliation import CayuReconciliationAdapter, ReconciliationResult


@dataclass(frozen=True, slots=True)
class ReconciliationItemResult:
    intent_id: str
    outcome: str
    result: ReconciliationResult | None = None
    error_type: str | None = None
    error_message: str | None = None


@dataclass(frozen=True, slots=True)
class ReconciliationBatchResult:
    worker_id: str
    processed: int
    reconciled: int
    deferred: int
    failed: int
    items: tuple[ReconciliationItemResult, ...]


class CayuReconciliationWorker:
    """Run one finite, sequential batch under per-intent fenced leases."""

    MAX_BATCH_SIZE = 100

    def __init__(
        self, adapter: CayuReconciliationAdapter, *, worker_id: str,
        lease_seconds: int = 60, max_batch_size: int = 20,
    ) -> None:
        if not isinstance(worker_id, str) or not worker_id.strip():
            raise ValidationError("worker_id is required")
        if isinstance(lease_seconds, bool) or not isinstance(lease_seconds, int) or not 1 <= lease_seconds <= 3600:
            raise ValidationError("lease_seconds must be between 1 and 3600")
        if isinstance(max_batch_size, bool) or not isinstance(max_batch_size, int) or not 1 <= max_batch_size <= self.MAX_BATCH_SIZE:
            raise ValidationError("max_batch_size must be between 1 and 100")
        self.adapter = adapter
        self.worker_id = worker_id.strip()
        self.lease_seconds = lease_seconds
        self.max_batch_size = max_batch_size

    def run_batch(self, intent_ids: Iterable[str]) -> ReconciliationBatchResult:
        if isinstance(intent_ids, (str, bytes)):
            raise ValidationError("intent_ids must be a finite iterable, not a string")
        try:
            iterator = iter(intent_ids)
        except TypeError as exc:
            raise ValidationError("intent_ids must be iterable") from exc
        ids = tuple(islice(iterator, self.max_batch_size + 1))
        if len(ids) > self.max_batch_size:
            raise ValidationError("Batch exceeds configured max_batch_size")
        if any(not isinstance(item, str) or not item.strip() for item in ids):
            raise ValidationError("Every intent_id must be a non-empty string")
        if len(set(ids)) != len(ids):
            raise ValidationError("Duplicate intent_ids are not allowed")

        items: list[ReconciliationItemResult] = []
        reconciled = deferred = failed = 0
        for intent_id in ids:
            try:
                result = self.adapter.reconcile(
                    intent_id, worker_id=self.worker_id,
                    lease_seconds=self.lease_seconds,
                )
                items.append(ReconciliationItemResult(
                    intent_id, result.outcome, result=result,
                ))
                if result.outcome == "RECONCILED":
                    reconciled += 1
                else:
                    deferred += 1
            except SCCError as exc:
                failed += 1
                items.append(ReconciliationItemResult(
                    intent_id, "FAILED", error_type=type(exc).__name__,
                    error_message=str(exc),
                ))
        return ReconciliationBatchResult(
            worker_id=self.worker_id, processed=len(items),
            reconciled=reconciled, deferred=deferred, failed=failed,
            items=tuple(items),
        )
