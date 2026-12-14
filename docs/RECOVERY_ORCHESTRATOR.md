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
