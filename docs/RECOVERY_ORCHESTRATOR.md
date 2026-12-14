# SCC Recovery Orchestrator

## Purpose

The Recovery Orchestrator prepares a bounded, immutable proposal from
Recovery Manager assessments. It is deliberately report-only in this
increment: it does not execute any proposed action.

## Eligible classifications

Only these classifications enter `eligible_intent_ids`:

- `READY_FOR_RECONCILIATION`: UNKNOWN intent with persisted runtime identity
  and UNKNOWN budget reservation.
- `RECONCILIATION_LEASE_EXPIRED`: expired reconciliation lease with persisted
  runtime identity and UNKNOWN budget reservation. The existing worker will
  acquire a new fencing token before inspecting the runtime.

All other classifications remain in `assessments` and count as blocked.
In particular, submission uncertainty, active leases, nonterminal submitted
tasks, missing runtime identity, and terminal/budget inconsistencies are not
automatically acted upon.

## Safety contract

- Bounded page size; default 20, hard ceiling 100.
- Does not claim a lease or invoke the reconciliation worker.
- Does not inspect Cayu or submit/resubmit tasks.
- Does not mutate execution state, budget state, or audit events.
- Does not release or settle reservations.
- Returns a proposal only; it is not an authorization to execute.

A future execution command must retain SCC authorization, current fencing,
runtime identity correlation, and verified terminal usage evidence. It must
not bypass the existing CayuReconciliationAdapter and BudgetLedger transaction.

## Invocation

```python
plan = orchestrator.prepare(limit=20, offset=0)
print(plan.discovered, plan.eligible, plan.blocked)
print(plan.eligible_intent_ids)
print(plan.counts)
```

The orchestrator's configured limit cannot exceed its RecoveryManager limit.
Pagination is offset-based and each call assesses one bounded page.
