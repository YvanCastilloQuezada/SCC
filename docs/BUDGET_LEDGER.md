# SCC — Budget Ledger

## Purpose

Reserve token and cost ceilings before an execution can cross the external
submission boundary. Record actual usage only when a trusted runtime/provider
receipt is available. Unknown usage retains its reservation and blocks reuse
of that budget.

## Accounting rules

- Budgets are scoped to an execution authorization.
- A reservation is created once per dispatch intent and is idempotent only
  when the requested amounts match exactly.
- Reservations are transactional under SQLite `BEGIN IMMEDIATE`; concurrent
  workers cannot reserve beyond the same authorization ceiling.
- Token and cost dimensions are independent. A reservation can cover one or
  both, but only dimensions with an explicit authorization ceiling.
- Settled usage replaces the reservation in aggregate accounting.
- Unknown usage continues to consume the full reserved amount. It is never
  interpreted as zero and cannot be settled by inventing a usage figure.
- Settlement is idempotent for the same receipt digest and values. Conflicting
  repeat settlement is rejected.
- Every reserved dimension must have a reported actual value before settlement;
  partial receipts cannot silently release the unreported dimension.
- Actual usage may exceed the reserved amount; the overrun is recorded as
  actual usage and therefore blocks subsequent reservations when the ceiling
  has been reached. The ledger does not pretend it can prevent provider-side
  overruns that were not stopped by the runtime.
- All ledger events are append-only.

## Current implementation

`src/scc_core/budget_ledger.py` provides `BudgetLedger`:

- `reserve(intent_id, reserved_tokens, reserved_cost_microunits)`
- `settle(intent_id, actual_tokens, actual_cost_microunits, usage_digest)`
- `mark_unknown(intent_id, reason)`
- `get(intent_id)`

The execution-governance transition `mark_submission_started` now checks,
inside the same SQLite transaction, that an authorization with token/cost
ceilings has a matching active reservation covering every configured
dimension. Missing ledger schema, missing reservation, UNKNOWN, or SETTLED
reservation fails closed. Exact reservation retries remain idempotent after
the dispatch intent advances; they cannot create or enlarge a hold.

The ledger is not yet exposed through the HTTP API and is not connected to a
Cayu callback or worker. No real provider usage has been measured. The caller
must settle only from a trusted usage receipt; uncertain outcomes must retain
their reservation as UNKNOWN.

## Not yet implemented

- API endpoints and principal authorization for budget administration.
- Provider/runtime receipt verification and trusted usage normalization.
- The explicit `reconcile_unknown` path now settles an UNKNOWN reservation
  only when the caller supplies a confirmed terminal runtime status, complete
  actual usage for every reserved dimension, a usage receipt digest, and an
  evidence digest. This records the evidence reference but does not itself
  authenticate Cayu/provider responses; the caller must verify the source.
- Wall-clock runtime enforcement and hard cancellation.
- Provider pricing conversion and versioned price books.
- Task-count budget semantics.
