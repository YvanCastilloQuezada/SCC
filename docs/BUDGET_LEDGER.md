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
- `reconcile_unknown(...)` — legacy single-ledger settlement; caller must verify evidence.
- `reconcile_execution(...)` — atomically closes a fenced RECONCILING dispatch intent and its UNKNOWN budget reservation in one SQLite transaction.
- `get(intent_id)`

The execution-governance transition `mark_submission_started` now checks,
inside the same SQLite transaction, that an authorization with token/cost
ceilings has a matching active reservation covering every configured
dimension. Missing ledger schema, missing reservation, UNKNOWN, or SETTLED
reservation fails closed. Exact reservation retries remain idempotent after
the dispatch intent advances; they cannot create or enlarge a hold.

`reconcile_execution` checks the persisted runtime name and execution ID,
reconciliation worker, current fencing token, unexpired lease, terminal status,
and complete reserved usage dimensions. It updates `dispatch_intents`,
`budget_reservations`, and both append-only event streams in one SQLite
transaction. A mismatched identity or stale lease rolls back the whole
operation. Exact post-commit retries are idempotent only when terminal state,
identity, evidence digest, usage digest, and actual values all match.

This closes the cross-ledger partial-commit gap, but does not authenticate
Cayu responses or provider receipts. The caller must verify the remote evidence
before invoking this method. The method is not exposed through the HTTP API and
is not connected to a worker; no live Cayu reconciliation or provider usage
has been measured.

## Not yet implemented

- API endpoints and principal authorization for budget administration.
- Provider/runtime receipt verification and trusted usage normalization.
- Cryptographic authentication and provenance verification of Cayu/runtime
  evidence and provider usage receipts remain external prerequisites.
- Wall-clock runtime enforcement and hard cancellation.
- Provider pricing conversion and versioned price books.
- Task-count budget semantics.
