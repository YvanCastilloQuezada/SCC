"""Bounded SCC recovery planning and explicitly approved execution."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Protocol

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


class ReconciliationBatchRunner(Protocol):
    """Minimal contract required from the fenced reconciliation worker."""

    max_batch_size: int

    def run_batch(self, intent_ids: Iterable[str]):
        ...


@dataclass(frozen=True, slots=True)
class RecoveryExecution:
    """Outcome of one explicitly approved execution request."""

    approved: int
    revalidated: int
    skipped_stale: tuple[str, ...]
    worker_result: object | None


class RecoveryOrchestrator:
    """Prepare plans and execute only explicitly approved eligible IDs."""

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
        """Discover one page and select states safe for fenced reconciliation."""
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

    def execute_approved(
        self,
        plan: RecoveryPlan,
        *,
        approved_intent_ids: Iterable[str],
        worker: ReconciliationBatchRunner,
    ) -> RecoveryExecution:
        """Revalidate and run only the exact IDs explicitly approved by caller.

        The worker remains responsible for fenced lease acquisition, runtime
        identity correlation, evidence verification and atomic budget settlement.
        This method never submits or resubmits runtime work.
        """
        if not isinstance(plan, RecoveryPlan):
            raise ValidationError("plan must be a RecoveryPlan")
        if isinstance(approved_intent_ids, (str, bytes)):
            raise ValidationError("approved_intent_ids must be a finite iterable")
        try:
            approved_iterator = iter(approved_intent_ids)
        except TypeError as exc:
            raise ValidationError("approved_intent_ids must be iterable") from exc

        from itertools import islice
        approved = tuple(islice(approved_iterator, self.max_batch_size + 1))
        if len(approved) > self.max_batch_size:
            raise ValidationError("Approved batch exceeds configured max_batch_size")
        if any(not isinstance(item, str) or not item.strip() for item in approved):
            raise ValidationError("Every approved intent ID must be non-empty")
        if len(set(approved)) != len(approved):
            raise ValidationError("Duplicate approved intent IDs are not allowed")

        planned = set(plan.eligible_intent_ids)
        if any(item not in planned for item in approved):
            raise ValidationError("Approval includes an ID outside the prepared eligible plan")
        if not approved:
            return RecoveryExecution(0, 0, (), None)

        runner_limit = getattr(worker, "max_batch_size", None)
        run_batch = getattr(worker, "run_batch", None)
        if (isinstance(runner_limit, bool) or not isinstance(runner_limit, int)
                or runner_limit < 1 or not callable(run_batch)):
            raise ValidationError("worker does not satisfy the bounded reconciliation contract")
        if len(approved) > runner_limit:
            raise ValidationError("Approved batch exceeds worker max_batch_size")

        current = self.recovery.assess(approved)
        still_eligible = tuple(
            item.intent_id for item in current.assessments
            if item.classification in self.EXECUTABLE_CLASSIFICATIONS
        )
        still_eligible_set = set(still_eligible)
        stale = tuple(item for item in approved if item not in still_eligible_set)
        if not still_eligible:
            return RecoveryExecution(len(approved), 0, stale, None)

        result = run_batch(still_eligible)
        return RecoveryExecution(len(approved), len(still_eligible), stale, result)


    def execute_with_approval(
        self,
        plan: RecoveryPlan,
        *,
        approval_id: str,
        approval_store,
        worker: ReconciliationBatchRunner,
    ) -> RecoveryExecution:
        """Consume a durable, single-use approval before bounded worker handoff.

        The approval is consumed before the worker call. A process crash after
        consumption therefore fails closed and requires a new operator approval;
        it never silently replays an already authorized batch.
        """
        from .recovery_approvals import RecoveryApprovalStore

        if not isinstance(approval_store, RecoveryApprovalStore):
            raise ValidationError("approval_store must be a RecoveryApprovalStore")
        if not isinstance(approval_id, str) or not approval_id.strip():
            raise ValidationError("approval_id is required")
        runner_limit = getattr(worker, "max_batch_size", None)
        run_batch = getattr(worker, "run_batch", None)
        if (isinstance(runner_limit, bool) or not isinstance(runner_limit, int)
                or runner_limit < 1 or not callable(run_batch)):
            raise ValidationError("worker does not satisfy the bounded reconciliation contract")
        pending = approval_store.get(approval_id)
        if len(pending.approved_intent_ids) > min(self.max_batch_size, runner_limit):
            raise ValidationError("Approved batch exceeds orchestrator or worker capacity")
        approval = approval_store.consume(approval_id, plan=plan)
        return self.execute_approved(
            plan,
            approved_intent_ids=approval.approved_intent_ids,
            worker=worker,
        )
