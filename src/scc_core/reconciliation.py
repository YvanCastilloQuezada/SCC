"""Fenced Cayu execution reconciliation under SCC authority.

The adapter never resubmits work. A caller-supplied verifier must authenticate
runtime evidence and extract complete reserved usage before budget closure.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Callable

from .budget_ledger import BudgetLedger, BudgetReservation
from .errors import ConflictError, ValidationError
from .execution_governance import ExecutionGovernanceStore
from .runtime import CayuRuntimeAdapter


@dataclass(frozen=True, slots=True)
class VerifiedExecutionEvidence:
    actual_tokens: int | None
    actual_cost_microunits: int | None
    usage_digest: str
    evidence_digest: str


@dataclass(frozen=True, slots=True)
class ReconciliationResult:
    outcome: str
    intent_id: str
    runtime_name: str
    runtime_execution_id: str
    observed_status: str
    reservation: BudgetReservation | None = None


EvidenceVerifier = Callable[[dict[str, Any]], VerifiedExecutionEvidence]


class CayuReconciliationAdapter:
    """Reconcile one persisted Cayu execution without creating new work."""

    _TERMINAL = {"SUCCEEDED", "FAILED", "CANCELLED"}
    _DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")

    def __init__(
        self,
        governance: ExecutionGovernanceStore,
        budget: BudgetLedger,
        runtime: CayuRuntimeAdapter,
        *,
        evidence_verifier: EvidenceVerifier,
    ) -> None:
        if not callable(evidence_verifier):
            raise ValidationError("A trusted evidence_verifier is required")
        self.governance = governance
        self.budget = budget
        self.runtime = runtime
        self.evidence_verifier = evidence_verifier

    @classmethod
    def _validate_digest(cls, value: str, field: str) -> None:
        if not isinstance(value, str) or not cls._DIGEST.fullmatch(value):
            raise ValidationError(f"{field} must be a lowercase sha256 digest")

    def reconcile(
        self, intent_id: str, *, worker_id: str, lease_seconds: int = 60,
    ) -> ReconciliationResult:
        before = self.governance.get_intent(intent_id)
        if before.runtime_name != self.runtime.runtime_name:
            raise ConflictError("Persisted runtime does not match this reconciler")
        if not before.runtime_execution_id:
            raise ConflictError("Persisted runtime execution identity is missing")

        claim = self.governance.claim_reconciliation(
            intent_id, worker_id=worker_id, lease_seconds=lease_seconds,
        )
        runtime_id = claim.runtime_execution_id
        if claim.runtime_name != self.runtime.runtime_name or runtime_id != before.runtime_execution_id:
            raise ConflictError("Runtime identity changed during reconciliation claim")

        raw = self.runtime.inspect(runtime_id)
        if not isinstance(raw, dict):
            raise ValidationError("Runtime inspection did not return an object")
        if raw.get("id") != runtime_id:
            raise ConflictError("Cayu response task ID does not match persisted execution")
        observed = raw.get("scc_status")
        if observed not in self._TERMINAL:
            return ReconciliationResult(
                "DEFERRED", intent_id, claim.runtime_name, runtime_id,
                observed if isinstance(observed, str) else "UNKNOWN",
            )

        verified = self.evidence_verifier(raw)
        if not isinstance(verified, VerifiedExecutionEvidence):
            raise ValidationError("Evidence verifier returned an invalid result")
        self._validate_digest(verified.usage_digest, "usage_digest")
        self._validate_digest(verified.evidence_digest, "evidence_digest")

        reservation = self.budget.reconcile_execution(
            intent_id, worker_id=worker_id, fencing_token=claim.fencing_token,
            runtime_name=claim.runtime_name, runtime_execution_id=runtime_id,
            terminal_status=observed, actual_tokens=verified.actual_tokens,
            actual_cost_microunits=verified.actual_cost_microunits,
            usage_digest=verified.usage_digest,
            evidence_digest=verified.evidence_digest,
        )
        return ReconciliationResult(
            "RECONCILED", intent_id, claim.runtime_name, runtime_id,
            observed, reservation,
        )
