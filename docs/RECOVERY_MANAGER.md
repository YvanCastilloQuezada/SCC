# SCC Recovery Manager

## Purpose

The Recovery Manager provides bounded, read-only triage of dispatch intents and
their budget reservations. It is a decision-support layer under SCC authority.

## Safety contract

- Does not mutate SQLite state or append events.
- Does not claim or renew leases.
- Does not call Cayu or inspect remote executions.
- Does not submit or resubmit tasks.
- Does not release or settle budget reservations.
- Does not treat missing runtime identity as proof that submission failed.
- Reconciliation remains delegated to the existing fenced
  `CayuReconciliationAdapter` and `CayuReconciliationWorker`.

## Classifications

| Classification | Meaning | Recommended next action |
|---|---|---|
| READY_FOR_RECONCILIATION | UNKNOWN intent, persisted runtime identity, UNKNOWN budget | Run bounded reconciliation |
| RECONCILIATION_LEASE_EXPIRED | Expired RECONCILING lease, identity and UNKNOWN budget present | Existing fenced reconciliation claim may reclaim |
| RECONCILIATION_LEASE_ACTIVE | Another worker holds a live lease | Wait |
| SUBMISSION_OUTCOME_UNCERTAIN | Submission began but external identity is absent | Operator review; never auto-resubmit |
| AWAITING_RUNTIME_TERMINAL | Runtime submission is recorded but not terminal | Inspect through reconciliation workflow |
| INCONSISTENT_TERMINAL | Intent is terminal but budget is not SETTLED | Operator review |
| *_BUDGET_MISMATCH | Intent and reservation state do not satisfy safe reconciliation preconditions | Operator review |

## Invocation

Construct `RecoveryManager(governance, budget)` and call
`assess(intent_ids)` with a finite iterable of known intent IDs. The batch is
bounded (default 20, hard maximum 100). Results include per-classification
counts and an assessment per intent.

This first slice intentionally does not discover candidates globally or run as
a daemon. Candidate discovery, API exposure, and operator-approved recovery
commands are separate future changes.

## Candidate discovery

`ExecutionGovernanceStore.list_recovery_candidate_ids(limit, offset)` provides
a deterministic, read-only query over persisted dispatch intents. It selects
nonterminal execution states and terminal intents whose budget reservation is
missing or not settled. Results are ordered by oldest `updated_at`, then
`intent_id`, and bounded to 1..500 rows.

`RecoveryManager.discover(limit, offset)` applies the manager's configured
batch ceiling (default 20, hard maximum 100), retrieves one page, and assesses
only those IDs. Pagination is offset-based; callers should keep page sizes
bounded and avoid assuming a multi-page scan is a single database snapshot.
Discovery does not mutate execution or budget state.
