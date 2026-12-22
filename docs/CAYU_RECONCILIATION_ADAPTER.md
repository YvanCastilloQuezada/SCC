# Cayu Reconciliation Adapter

## Purpose

CayuReconciliationAdapter reconciles an already-persisted Cayu task. It does
not create, retry, or resubmit work. SCC remains the authority for identity,
leases, terminal closure and budget settlement.

## Flow

1. Load the dispatch intent and require its persisted runtime name to match
   the configured Cayu adapter.
2. Claim reconciliation with a bounded lease and fencing token.
3. Inspect the persisted Cayu task ID using the existing read-only HTTP route.
4. Require the returned id to equal the persisted runtime execution ID.
5. Normalize status using the existing conservative Cayu status map.
6. For nonterminal or unknown statuses, return DEFERRED; budget remains
   UNKNOWN. The lease expires and can be safely reclaimed.
7. For terminal status, call the mandatory evidence verifier.
8. The verifier must authenticate remote evidence, extract every reserved
   usage dimension, and return immutable SHA-256 digests.
9. Call BudgetLedger.reconcile_execution to atomically close execution and
   settle the reservation under the current fencing token.

## Trust boundary

Cayu task detail does not, by itself, prove provider billing or token usage.
The adapter does not infer usage from result, status, elapsed time, or missing
fields. A deployment must supply a verifier that validates provenance and
semantics of its runtime/provider receipt. If complete reserved usage is not
available, reconciliation fails closed and the reservation remains UNKNOWN.

The current implementation normalizes native CAYU task statuses: completed,
failed, and cancelled are terminal. Other statuses are deferred. No worker
loop, scheduler, automatic polling, live server call, or automatic retry is
introduced.

## Validation boundary

Unit tests use a fake transport and verifier. They do not establish live Cayu
connectivity, provider receipt authenticity, or production deployment safety.
