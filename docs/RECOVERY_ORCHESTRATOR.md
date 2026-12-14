# SCC Recovery Orchestrator

## Purpose

The Recovery Orchestrator prepares bounded recovery plans and supports an
explicitly approved, bounded handoff to the existing reconciliation worker.

## Eligible classifications

Only these classifications enter `eligible_intent_ids`:

- `READY_FOR_RECONCILIATION`: UNKNOWN intent with persisted runtime identity
  and UNKNOWN budget reservation.
- `RECONCILIATION_LEASE_EXPIRED`: expired reconciliation lease with persisted
  runtime identity and UNKNOWN budget reservation. The existing worker acquires
  a new fencing token before inspecting the runtime.

All other classifications remain blocked. Submission uncertainty, active
leases, nonterminal submitted tasks, missing runtime identity, and
terminal/budget inconsistencies are not automatically acted upon.

## Explicit execution

`execute_approved(plan, approved_intent_ids, worker)` is a separate,
explicit call. The caller must provide the exact approved ID subset from the
prepared plan. The orchestrator:

1. Rejects IDs outside the plan, duplicates, blank IDs and oversized batches.
2. Checks the worker's declared batch ceiling.
3. Reassesses every approved intent immediately before handoff.
4. Skips IDs whose current state is no longer eligible.
5. Passes only the still-eligible IDs to the bounded reconciliation worker.

The worker remains responsible for fenced lease acquisition, runtime identity
correlation, terminal evidence verification and atomic budget settlement.
The orchestrator never submits or resubmits tasks.

This method-level approval is an explicit caller decision, not a durable
operator-approval record or an authorization bypass. Production API exposure
must authenticate the operator and persist approval evidence before invoking it.

## Safety contract

- Bounded page and execution sizes; default 20, hard ceiling 100.
- No daemon, scheduler, automatic retry or candidate polling.
- No release or settlement outside the existing evidence-verified ledger path.
- No automatic action for uncertain submission outcomes.
- A revalidation-to-claim race is contained by the worker's transactional
  fenced claim; the worker must not be replaced with an unfenced implementation.

## Invocation

```python
plan = orchestrator.prepare(limit=20, offset=0)
approved_ids = ("intent-id-explicitly-approved-by-operator",)
result = orchestrator.execute_approved(
    plan,
    approved_intent_ids=approved_ids,
    worker=reconciliation_worker,
)
print(result.approved, result.revalidated, result.skipped_stale)
```


## Durable operator approval

`RecoveryApprovalStore` stores an immutable approval scope in the same SCC
SQLite database and appends creation, consumption and revocation evidence to
`governance_events`. The mutable state is separate from the immutable
approval record.

An approval binds:
- the exact deterministic recovery-plan snapshot digest, including intent and budget states, classification, recommended action, runtime name and execution ID, and current claim owner/expiry;
- the exact approved intent ID subset;
- authenticated operator identity supplied by the caller;
- a mandatory reason;
- an expiry no more than 24 hours after creation.

The store rejects IDs outside the plan, duplicate IDs, expired approvals,
changed plan snapshots, revoked approvals and replay after consumption.
Consumption is atomic and single-use. `execute_with_approval` consumes
the approval before revalidating and handing the approved subset to the
bounded worker. If the process fails after consumption, the approval is not
replayed; an operator must issue a new approval.

Example:

```python
approval = approval_store.create(
    plan,
    approved_intent_ids=("intent-id-1",),
    approver_id=authenticated_principal.subject,
    reason="Reviewed runtime identity and terminal receipt gap",
    expires_at=expiry_iso8601,
)
result = orchestrator.execute_with_approval(
    plan,
    approval_id=approval.approval_id,
    approval_store=approval_store,
    worker=reconciliation_worker,
)
```

The store does not authenticate the operator itself. The API/service boundary
must authenticate the principal and must not accept `approver_id` directly
from an untrusted request body. The approval record authorizes only recovery
reconciliation; it does not authorize new submissions or resubmissions.
