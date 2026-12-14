# SCC — Execution Governance

## Purpose

Define the durable control boundary between SCC planning and external side effects.
A published plan is not an execution authorization. No task may be dispatched merely
because it appears in a published plan or is ready in the dependency graph.

SCC remains the authority. Cayu is an execution runtime and never becomes the
source of truth for project intent, authorization, budgets, or completion.

## Invariants

1. **Deny by default.** Missing, expired, revoked, malformed, or ambiguous authorization
   prevents dispatch.
2. **Plan is not permission.** Publishing a plan revision does not authorize execution.
3. **Persist before effects.** SCC must persist the authorization decision and dispatch
   intent before contacting Cayu.
4. **No blind retry.** A timeout or process crash after a possible external submission
   becomes UNKNOWN until reconciled. SCC must not create a second external execution
   merely because it lacks a response.
5. **Idempotency is scoped.** Every dispatch intent has a stable SCC operation ID and
   idempotency key. Reusing a key with a different request digest is a conflict.
6. **Bounded claims.** A worker claim has an owner, expiry, attempt number, and fencing
   token. Expired claims may be reclaimed only after reconciliation establishes that
   no untracked side effect can be created.
7. **Budgets are enforceable.** Authorization can constrain task count, wall-clock
   duration, token/cost budget when measurable, concurrency, and allowed action types.
   An unknown cost is not treated as zero.
8. **Auditable decisions.** Allow, deny, approval, revocation, claim, dispatch intent,
   runtime correlation, reconciliation, and terminal outcomes are append-only evidence.
9. **Explicit terminal evidence.** Runtime status alone does not prove task acceptance
   criteria. SCC completion requires its own evidence contract.
10. **No exactly-once claim.** Across an external runtime boundary, SCC can enforce
    durable intent and conservative at-most-once submission attempts, but cannot promise
    exactly-once side effects without runtime cooperation and idempotency guarantees.

## Execution lifecycle

The lifecycle is deliberately split into authorization, claim, submission, and
reconciliation:

1. A caller requests execution for a task belonging to a published plan revision.
2. SCC validates project/plan/task membership, dependency readiness, action policy,
   requester identity, approval requirements, and budget envelope.
3. SCC persists an authorization decision (ALLOW or DENY) with policy version,
   principal, scope, limits, expiry, and reason.
4. If allowed, SCC creates a durable dispatch intent in PREPARED state.
5. A worker claims the intent with a bounded lease and monotonically increasing
   fencing token.
6. Before calling Cayu, the worker records SUBMISSION_STARTED for that intent.
7. A confirmed Cayu response records the runtime name and execution ID.
8. A timeout, lost connection, or worker crash after SUBMISSION_STARTED becomes
   UNKNOWN. Recovery first queries/reconciles by stable correlation identifiers;
   it does not blindly submit again.
9. SCC records runtime observations and evaluates task acceptance criteria separately.
10. Only SCC may mark the task complete after required evidence is present.

## Proposed durable records

### ExecutionAuthorization

- authorization_id
- project_id, plan_id, task_id
- principal_id and principal_type
- decision: ALLOW | DENY | REQUIRES_APPROVAL
- action_scope and policy_version
- limits_json (concurrency, deadline, task/token/cost ceilings)
- request_digest
- decided_at, expires_at
- revoked_at, revocation_reason

### DispatchIntent

- intent_id and operation_id
- authorization_id
- project_id, plan_id, task_id
- state: PREPARED | CLAIMED | SUBMISSION_STARTED | SUBMITTED |
  RECONCILING | UNKNOWN | SUCCEEDED | FAILED | CANCELLED
- idempotency_key and request_digest
- claim_owner, claim_expires_at, fencing_token
- attempt_number
- runtime_name, runtime_execution_id
- created_at, updated_at

### ExecutionEvidence

- evidence_id
- intent_id / operation_id
- evidence_type, source, observed_at
- content_digest and bounded metadata
- verification_status

Records that represent decisions and evidence are immutable. State changes are
represented by new audit events or constrained transitions, not silent rewrites.

## Recovery rules

- PREPARED with no claim: safe to claim.
- CLAIMED with expired lease and no SUBMISSION_STARTED event: reclaim with a new
  fencing token.
- SUBMISSION_STARTED without confirmed response: UNKNOWN; reconcile before any retry.
- SUBMITTED with runtime correlation: inspect runtime and update observation.
- Runtime unavailable: retain UNKNOWN/RECONCILING; do not infer failure.
- A stale worker with an old fencing token cannot update current intent state.
- Revocation blocks future claims/submissions. It cannot guarantee cancellation of
  an external execution already accepted by Cayu.

## Concurrency and budgets

- Enforce per-project and global concurrency limits transactionally at claim time.
- Enforce authorization expiry and revocation immediately before submission.
- Enforce wall-clock deadlines using UTC timestamps and monotonic runtime timers where
  available.
- Token/cost ceilings are enforceable only when the runtime exposes trustworthy usage.
  Otherwise mark the dimension UNMETERED and require a conservative policy; never
  fabricate usage.
- Parallel DAG waves are eligible candidates, not permission to exceed concurrency caps.

## Implementation sequence

1. Add versioned governance schema without changing or rewriting existing F1 data.
2. Add immutable authorization decisions and revocation records.
3. Add dispatch intents, claims, leases, and fencing tokens.
4. Add a transactional claim service with concurrency and expiry checks.
5. Add a submission boundary that records SUBMISSION_STARTED before calling Cayu.
6. Add reconciliation interfaces and restart recovery; never retry UNKNOWN blindly.
7. Add API routes only after domain and persistence tests pass.
8. Add fault-injection tests for crash windows, lease expiry, duplicate claims,
   revocation races, concurrency caps, and uncertain runtime submissions.
9. Only then consider an opt-in worker. No background auto-execution by default.

## Acceptance criteria

- Denied, expired, revoked, or missing authorization produces zero runtime calls.
- A published plan alone produces zero runtime calls.
- Concurrent workers cannot hold the same valid claim/fencing token.
- A stale worker cannot overwrite a newer claim.
- Duplicate request delivery does not create a second dispatch intent.
- A different payload under the same idempotency key is rejected.
- Crash before SUBMISSION_STARTED is safely reclaimable.
- Crash after SUBMISSION_STARTED is UNKNOWN and is reconciled without blind resubmission.
- Global and per-project concurrency limits hold under concurrent transactions.
- Every decision and state transition has durable audit evidence.
- Existing F1 and Project Director tests remain green.

## Implemented slices (local validation required)

The implementation in `src/scc_core/execution_governance.py` currently includes:

- Separate versioned governance schema, now at version 3, with additive migrations
  from versions 1 and 2; the existing core schema is not rewritten.
- Authorization decisions scoped to a published plan task and project.
- Deny-by-default intent creation: only active ALLOW decisions can create intents.
- Authorization expiry and revocation checks.
- Idempotent dispatch-intent creation with request-digest conflict detection.
- Transactional worker claims with bounded leases and monotonically increasing fencing tokens.
- Submission-start transition that rechecks lease ownership, fencing token, expiry,
  revocation and deadline immediately before the external-I/O boundary.
- Durable global and per-project concurrency ceilings configured through
  `set_capacity_limit`.
- Enforcement of authorization-level `max_concurrency`.
- Capacity checks and claim acquisition run in the same `BEGIN IMMEDIATE` transaction.
  Expired CLAIMED leases do not consume capacity; SUBMISSION_STARTED, SUBMITTED,
  RECONCILING and UNKNOWN intents conservatively retain capacity until reconciled.
- Governance events record capacity-limit changes.
- Runtime submission identity is persisted once: runtime name, external execution ID,
  and normalized initial status. Repeated exact recording is idempotent; conflicting
  identity or state changes are rejected.
- UNKNOWN intents with a durable external identity can be claimed for reconciliation
  using a bounded lease and a new fencing token.
- Reconciliation can finish only with SUCCEEDED, FAILED, or CANCELLED plus a non-empty
  evidence digest. Stale workers and non-terminal observations are rejected.
- Governance tests cover project and authorization ceilings, runtime identity, fenced
  reconciliation, and schema migration.

**Still not implemented:** automated Cayu inspection/reconciliation orchestration,
cryptographic verification of runtime evidence, atomic cross-ledger reconciliation
between dispatch state and budget settlement, task-count semantics/enforcement,
wall-clock enforcement after submission, allowed-action enforcement at the runtime
boundary, API routes, approval workflow, and worker process. The current
expired-lease test still simulates expiry by changing its timestamp directly in the test
database; it is not a production recovery workflow.

## Explicit non-goals

- No modification to upstream Cayu.
- No promise of exactly-once external side effects.
- No autonomous scheduler or worker activation in this design stage.
- No treating a Cayu terminal status as proof that SCC acceptance criteria passed.
- No public internet exposure or production security claim.
