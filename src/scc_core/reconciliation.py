from __future__ import annotations
from .errors import ConflictError, ValidationError  # noqa: F401

import re
from dataclasses import dataclass
from typing import Any, Callable

from .budget_ledger import BudgetLedger, BudgetReservation
from .execution_governance import ExecutionGovernanceStore
from .operation_authority import AuthorityError, TrustedOperationContext
from .runtime import RuntimeAdapter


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


# Firma endurecida: el verificador ya no recibe solo `raw`; recibe el
# TrustedOperationContext reconstruido por SCC.
EvidenceVerifier = Callable[
    [dict[str, Any], TrustedOperationContext],
    VerifiedExecutionEvidence,
]

AuthorityResolver = Callable[[str, str], TrustedOperationContext]


class CayuReconciliationAdapter:
    _TERMINAL = {"SUCCEEDED", "FAILED", "CANCELLED"}

    def __init__(
        self,
        *,
        runtime: RuntimeAdapter,
        governance: ExecutionGovernanceStore,
        budget: BudgetLedger,
        evidence_verifier: EvidenceVerifier,
        authority_resolver: AuthorityResolver,
    ) -> None:
        self.runtime = runtime
        self.governance = governance
        self.budget = budget
        self.evidence_verifier = evidence_verifier
        self.authority_resolver = authority_resolver

    def reconcile(
        self, intent_id: str, *, worker_id: str, lease_seconds: int = 60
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

        # --- SCC authority gate -----------------------------------------
        # Reconstruct the SCC authority chain from durable records before
        # trusting any runtime-reported evidence. If this fails, the budget
        # must NOT be settled: the execution cannot move to settlement
        # merely because CAYU reported terminal.
        context = self.authority_resolver(runtime_id, claim.runtime_name)

        # --- Evidence verification with trusted context -----------------
        verified = self.evidence_verifier(raw, context)
        if not isinstance(verified, VerifiedExecutionEvidence):
            raise ValidationError("Evidence verifier returned an invalid result")
        self._validate_digest(verified.usage_digest, "usage_digest")
        self._validate_digest(verified.evidence_digest, "evidence_digest")

        # --- Atomic settlement (intent + budget) ------------------------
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

    @staticmethod
    def _validate_digest(value: str, field: str) -> None:
        if not isinstance(value, str) or not re.fullmatch(
            r"sha256:[0-9a-f]{64}", value
        ):
            raise ValidationError(f"{field} must be a lowercase sha256 digest")


__all__ = [
    "AuthorityResolver",
    "CayuReconciliationAdapter",
    "EvidenceVerifier",
    "ReconciliationResult",
    "VerifiedExecutionEvidence",
]
