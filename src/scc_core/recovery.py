"""Read-only recovery triage for SCC dispatch intents.

This module classifies persisted execution/budget state. It never changes
state, releases reservations, claims leases, inspects Cayu, or resubmits work.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from itertools import islice
from typing import Iterable

from .budget_ledger import BudgetLedger, BudgetReservation
from .errors import NotFoundError, ValidationError
from .execution_governance import DispatchIntent, ExecutionGovernanceStore


@dataclass(frozen=True, slots=True)
class RecoveryAssessment:
    intent_id: str
    intent_state: str
    budget_state: str | None
    classification: str
    recommended_action: str
    runtime_name: str | None
    runtime_execution_id: str | None
    claim_owner: str | None
    claim_expires_at: str | None


@dataclass(frozen=True, slots=True)
class RecoveryBatch:
    processed: int
    counts: dict[str, int]
    assessments: tuple[RecoveryAssessment, ...]


class RecoveryManager:
    """Produce bounded, read-only recovery assessments for selected intents."""

    MAX_BATCH_SIZE = 100
    _TERMINAL = {"SUCCEEDED", "FAILED", "CANCELLED"}

    def __init__(
        self,
        governance: ExecutionGovernanceStore,
        budget: BudgetLedger,
        *,
        max_batch_size: int = 20,
    ) -> None:
        if (isinstance(max_batch_size, bool)
                or not isinstance(max_batch_size, int)
                or not 1 <= max_batch_size <= self.MAX_BATCH_SIZE):
            raise ValidationError("max_batch_size must be between 1 and 100")
        self.governance = governance
        self.budget = budget
        self.max_batch_size = max_batch_size

    @staticmethod
    def _lease_expired(value: str | None) -> bool:
        if not value:
            return True
        try:
            expiry = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except (TypeError, ValueError) as exc:
            raise ValidationError("Persisted claim expiry is not valid ISO-8601") from exc
        if expiry.tzinfo is None:
            raise ValidationError("Persisted claim expiry must include a timezone")
        return expiry.astimezone(timezone.utc) <= datetime.now(timezone.utc)

    @classmethod
    def _classify(
        cls, intent: DispatchIntent, reservation: BudgetReservation | None,
    ) -> RecoveryAssessment:
        budget_state = reservation.state if reservation is not None else None
        has_runtime_identity = bool(
            intent.runtime_name and intent.runtime_name.strip()
            and intent.runtime_execution_id and intent.runtime_execution_id.strip()
        )

        if intent.state in cls._TERMINAL:
            if budget_state == "SETTLED":
                classification, action = "CLOSED", "NO_ACTION"
            else:
                classification, action = "INCONSISTENT_TERMINAL", "OPERATOR_REVIEW"
        elif intent.state == "SUBMISSION_STARTED":
            classification, action = (
                "SUBMISSION_OUTCOME_UNCERTAIN",
                "OPERATOR_REVIEW_NO_AUTOMATIC_RESUBMISSION",
            )
        elif intent.state == "SUBMITTED":
            classification, action = (
                "AWAITING_RUNTIME_TERMINAL",
                "INSPECT_RUNTIME_THROUGH_RECONCILIATION_WORKFLOW",
            )
        elif intent.state == "UNKNOWN":
            if not has_runtime_identity:
                classification, action = (
                    "UNKNOWN_WITHOUT_RUNTIME_IDENTITY", "OPERATOR_REVIEW"
                )
            elif reservation is None:
                classification, action = (
                    "MISSING_BUDGET_RESERVATION", "OPERATOR_REVIEW"
                )
            elif budget_state != "UNKNOWN":
                classification, action = (
                    "EXECUTION_BUDGET_STATE_MISMATCH", "OPERATOR_REVIEW"
                )
            else:
                classification, action = (
                    "READY_FOR_RECONCILIATION", "RUN_BOUNDED_RECONCILIATION"
                )
        elif intent.state == "RECONCILING":
            if not has_runtime_identity:
                classification, action = (
                    "RECONCILING_WITHOUT_RUNTIME_IDENTITY", "OPERATOR_REVIEW"
                )
            elif not cls._lease_expired(intent.claim_expires_at):
                classification, action = (
                    "RECONCILIATION_LEASE_ACTIVE", "WAIT_FOR_CURRENT_WORKER"
                )
            elif reservation is None or budget_state != "UNKNOWN":
                classification, action = (
                    "EXPIRED_LEASE_BUDGET_MISMATCH", "OPERATOR_REVIEW"
                )
            else:
                classification, action = (
                    "RECONCILIATION_LEASE_EXPIRED",
                    "RECLAIMABLE_BY_FENCED_RECONCILIATION",
                )
        else:
            classification, action = "NOT_A_RECOVERY_CANDIDATE", "NO_ACTION"

        return RecoveryAssessment(
            intent.intent_id, intent.state, budget_state, classification, action,
            intent.runtime_name, intent.runtime_execution_id,
            intent.claim_owner, intent.claim_expires_at,
        )

    def discover(
        self, *, limit: int | None = None, offset: int = 0,
    ) -> RecoveryBatch:
        """Discover and assess a bounded page of persisted recovery candidates."""
        page_size = self.max_batch_size if limit is None else limit
        if (isinstance(page_size, bool) or not isinstance(page_size, int)
                or not 1 <= page_size <= self.max_batch_size):
            raise ValidationError(
                "limit must be between 1 and configured max_batch_size"
            )
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            raise ValidationError("offset must be a non-negative integer")
        candidate_ids = self.governance.list_recovery_candidate_ids(
            limit=page_size, offset=offset,
        )
        return self.assess(candidate_ids)

    def assess(self, intent_ids: Iterable[str]) -> RecoveryBatch:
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

        assessments: list[RecoveryAssessment] = []
        for intent_id in ids:
            intent = self.governance.get_intent(intent_id)
            try:
                reservation = self.budget.get(intent_id)
            except NotFoundError:
                reservation = None
            assessments.append(self._classify(intent, reservation))

        counts: dict[str, int] = {}
        for item in assessments:
            counts[item.classification] = counts.get(item.classification, 0) + 1
        return RecoveryBatch(len(assessments), counts, tuple(assessments))
