"""Bounded SCC reconciliation polling over the existing durable dispatch-intent store.

This module is a supervisor-friendly loop, not a task engine. CAYU remains the
execution engine; SCC owns claims, fencing, evidence verification and settlement.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Callable

from .errors import ConflictError, NotFoundError, ValidationError
from .execution_governance import ExecutionGovernanceStore
from .opportunity_reconciliation import SCCOpportunityReconciliationAdapter

_LOG = logging.getLogger(__name__)
_ELIGIBLE_STATES = {"SUBMITTED", "UNKNOWN", "RECONCILING"}


@dataclass(frozen=True, slots=True)
class ReconciliationBatch:
    scanned: int
    attempted: int
    reconciled: int
    deferred: int
    skipped: int
    failed: int


class SCCOpportunityReconciliationRunner:
    """Poll bounded recovery candidates and delegate each claim to the SCC adapter.

    The adapter performs the authoritative lease/fencing claim. This runner
    never dispatches work, edits budgets, or reads CAYU directly.
    """

    def __init__(
        self,
        *,
        governance: ExecutionGovernanceStore,
        adapter: SCCOpportunityReconciliationAdapter,
        batch_size: int = 20,
        logger: logging.Logger | None = None,
    ) -> None:
        if isinstance(batch_size, bool) or not isinstance(batch_size, int) or not 1 <= batch_size <= 500:
            raise ValidationError("batch_size must be between 1 and 500")
        self.governance = governance
        self.adapter = adapter
        self.batch_size = batch_size
        self.logger = logger or _LOG

    def run_once(self) -> ReconciliationBatch:
        candidates = self.governance.list_reconciliation_candidate_ids(limit=self.batch_size)
        attempted = reconciled = deferred = skipped = failed = 0
        for intent_id in candidates:
            try:
                intent = self.governance.get_intent(intent_id)
                # Submission recovery is a different state machine. It must not
                # be mistaken for task readback or resubmitted by this poller.
                if (
                    intent.state not in _ELIGIBLE_STATES
                    or intent.runtime_name != "cayu"
                    or not intent.runtime_execution_id
                ):
                    skipped += 1
                    continue
                attempted += 1
                result = self.adapter.reconcile(intent_id)
                if result.outcome == "RECONCILED":
                    reconciled += 1
                elif result.outcome == "DEFERRED":
                    deferred += 1
                else:
                    skipped += 1
            except (ConflictError, NotFoundError) as exc:
                # A competing worker may win the claim between list and get.
                skipped += 1
                self.logger.info("Reconciliation candidate %s was not claimable: %s", intent_id, type(exc).__name__)
            except Exception:
                failed += 1
                self.logger.exception("Reconciliation failed for intent %s", intent_id)
        return ReconciliationBatch(
            scanned=len(candidates), attempted=attempted, reconciled=reconciled,
            deferred=deferred, skipped=skipped, failed=failed,
        )

    def run_forever(
        self,
        *,
        interval_seconds: float = 15.0,
        stop_requested: Callable[[], bool] = lambda: False,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        """Run until the supervisor requests shutdown; exceptions do not kill the loop."""
        if isinstance(interval_seconds, bool) or interval_seconds <= 0:
            raise ValidationError("interval_seconds must be positive")
        while not stop_requested():
            try:
                summary = self.run_once()
                self.logger.info("SCC reconciliation batch: %s", summary)
            except Exception:
                self.logger.exception("SCC reconciliation batch failed")
            if not stop_requested():
                sleep(interval_seconds)


__all__ = ["ReconciliationBatch", "SCCOpportunityReconciliationRunner"]
