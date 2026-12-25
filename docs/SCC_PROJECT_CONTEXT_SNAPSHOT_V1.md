# SCC Project Context Snapshot v1

**Status:** contract specification only; implementation and runtime E2E are pending.  
**Owner:** SCC governance.  
**Consumer:** CAYU native operational engine through the existing governed dispatch/IPC path.  
**Canonical persistence:** existing SCC SQLite records; no parallel project-memory or execution store.

## 1. Purpose

Project Context Snapshot v1 is an immutable, bounded, provenance-bearing projection of the approved SCC project state required for one governed CAYU operation.

It is not:
- a copy of all project memory or session history;
- a new task/worker/scheduler/orchestration engine;
- an authorization grant;
- an alternate dispatch API;
- a replacement for CAYU session memory, context projection or Knowledge.

SCC constructs and authorizes the snapshot. CAYU validates and consumes it as execution context. CAYU retains ownership of runtime sessions, tasks, workers, context compaction, runtime memory, usage and recovery. SCC retains the institutional project record, approvals, accepted decisions and final acceptance.

## 2. Versioned envelope

The snapshot is serialized as canonical JSON (UTF-8, deterministic key ordering and separators) and carries a SHA-256 digest over the envelope excluding the digest field itself.

Required envelope:

```json
{
  "contract": "scc.project_context_snapshot",
  "contract_version": "1.0",
  "snapshot_id": "pcs_<stable-id>",
  "created_at": "RFC3339 UTC timestamp",
  "expires_at": "RFC3339 UTC timestamp",
  "project": {
    "project_id": "prj_...",
    "baseline_revision": "project-baseline-revision",
    "objective_id": "obj_...",
    "plan_id": "plan_...",
    "plan_revision": 3
  },
  "request": {
    "operation_id": "op_...",
    "task_id": "tsk_...",
    "principal_id": "verified-SCC-principal",
    "action": "bounded.action",
    "idempotency_key": "stable-operation-key",
    "authorization_ref": "auth_..."
  },
  "scope": {
    "route": "A|B|project-defined-route",
    "stage": "stage-id",
    "included_paths": [],
    "excluded_paths": [],
    "side_effects": [],
    "stop_conditions": []
  },
  "goal": {
    "statement": "approved outcome",
    "requirements": [],
    "constraints": [],
    "assumptions": [],
    "unknowns": [],
    "risks": [],
    "dependencies": []
  },
  "context_items": [
    {
      "context_id": "ctx_...",
      "kind": "decision|requirement|source|artifact|lesson",
      "content": "bounded approved content or a resolvable reference",
      "source_ref": "canonical SCC source reference",
      "source_digest": "sha256:...",
      "validation_status": "ACCEPTED|VERIFIED",
      "record_revision": "revision-or-source-id",
      "sensitivity": "classification"
    }
  ],
  "team": {
    "required_roles": [],
    "candidate_agent_refs": [],
    "selection_policy_ref": "policy/catalog revision"
  },
  "prompt_package": {
    "prompt_ref": "approved prompt package reference",
    "prompt_digest": "sha256:...",
    "director_revision": "prompt-director revision"
  },
  "acceptance": {
    "criteria": [],
    "required_evidence": [],
    "review_roles": []
  },
  "budget": {
    "max_tokens": 0,
    "max_cost_microunits": 0,
    "deadline": "RFC3339 UTC timestamp"
  },
  "authorization": {
    "authorization_ref": "auth_...",
    "policy_version": "policy revision",
    "decision": "ALLOW",
    "expires_at": "RFC3339 UTC timestamp"
  },
  "snapshot_digest": "sha256:..."
}
```

All optional arrays may be empty but must be present in the canonical serialization. The schema is closed to undeclared keys in v1. The example values are illustrative, not defaults or grants.

## 3. Construction rules (SCC)

1. The caller identity must originate from SCC's trusted principal resolver. JSON fields cannot establish identity.
2. The project access layer must confirm an active ACL grant appropriate to the operation.
3. The Project Director must resolve the objective, immutable plan revision and task from canonical SCC records and verify that all belong to the same project.
4. Project baseline, requirements and decisions must be read from SCC-owned records. Memory candidates in PROPOSED/PENDING_REVIEW are excluded.
5. Context selection is bounded and stage-specific. Every item carries a stable source reference, digest, revision and accepted/verified status. Unresolvable sources are not inlined as facts.
6. Candidate agents and role requirements are proposals/context only. They cannot activate agents or grant runtime permission. CAYU chooses actual workers/models/tools inside the authorized envelope.
7. Prompt package is immutable and digest-bound. Prompt content cannot grant authority, expand scope or override authorization.
8. Snapshot expiry must not exceed authorization expiry or the operation deadline.
9. Canonical JSON digest is computed before the existing governed dispatch digest. The entire snapshot (including digest) is included in the governed operation payload so the current request digest/idempotency contract binds it.
10. A retry with the same idempotency key and same payload is reconciled through the existing coordinator. A retry that changes snapshot digest with the same idempotency key is a conflict, not a new task.

## 4. CAYU validation rules

CAYU must reject before scheduling when any of these conditions holds:
- unsupported contract/version or unknown fields;
- schema/size limit violations;
- invalid or expired timestamps;
- snapshot digest mismatch;
- authorization absent, expired, not ALLOW, or not matching the operation;
- project/plan/task/operation/principal/action/idempotency identity mismatch;
- snapshot plan revision is not the published revision SCC authorized;
- budget exceeds SCC authorization envelope;
- prompt/context references are missing or their digest does not match;
- request asks for side effects absent from the authorized scope.

CAYU must not reinterpret or extend project scope. It may use native agent selection, workers, tools, memory, sessions, context projection and task scheduling only within this snapshot and its native runtime policy.

## 5. Receipt extension

The existing SCC↔CAYU receipt/evidence chain remains authoritative. Add these identity fields to the receipt/result envelope:

- `snapshot_id`
- `snapshot_digest`
- `contract_version`
- `operation_id`
- `project_id`
- `plan_id` and plan revision
- `scc_task_id`
- `authorization_ref`
- `payload_digest`
- `cayu_task_id` / runtime execution ID
- terminal status and reconciliation status
- usage and cost measurements (unknown if not reported)
- artifact/evidence references with digests
- CAYU build/version identity

SCC independently verifies the receipt against its persisted OperationRequest, trusted operation context, authorization, exact snapshot digest and CAYU evidence. A receipt or agent statement cannot accept the project deliverable. SCC acceptance remains a separate action.

## 6. Ownership map

| Concern | Owner |
|---|---|
| Project identity, baseline, accepted requirements/decisions | SCC |
| Project ACL, approval, authorization, budget ceiling | SCC |
| Snapshot creation and digest | SCC |
| Agent-role proposal and prompt package approval | SCC |
| Actual runtime agent/model/worker assignment | CAYU |
| Execution tasks, workflows, sessions, runtime memory/Knowledge, compaction, recovery | CAYU |
| Technical code execution when delegated | OpenCode, only under CAYU's bounded assignment |
| Operation correlation and evidence verification | SCC adapter/evidence verifier |
| Final project acceptance and institutional memory update | SCC |

## 7. Integration points

Do not add a second dispatch mechanism. The intended flow is:

`SCC Project Director + accepted project memory + ACL + approved prompt/team package`
→ `ProjectContextSnapshot v1`
→ existing `GovernedDispatchCoordinator.dispatch(... payload=...)`
→ existing `OperationRequest` / idempotency / durable authorization
→ existing CAYU IPC/native adapter
→ existing CAYU task/session/workers
→ extended receipt with snapshot identity
→ existing SCC reconciliation/evidence verifier
→ SCC acceptance and accepted-memory update.

The current `GovernedDispatchCoordinator` computes its request digest across principal, project, plan, task, action and payload. Snapshot content therefore belongs in the payload and must be immutable. Do not separately persist an unsynchronized copy of the payload in a new store.

## 8. Contract tests required

| ID | Test | Expected |
|---|---|---|
| PCS-01 | Stable canonical serialization | Same input produces same digest |
| PCS-02 | Context source modified after capture | Digest/reference validation fails |
| PCS-03 | Proposed memory candidate | Excluded |
| PCS-04 | Cross-project objective/plan/task | Rejected before dispatch |
| PCS-05 | Caller-supplied principal mismatch | Rejected |
| PCS-06 | Expired authorization/snapshot | Rejected |
| PCS-07 | Snapshot exceeds authorized budget | Rejected |
| PCS-08 | Prompt digest altered | Rejected |
| PCS-09 | Same idempotency key and same snapshot | One operation; reconciled retry |
| PCS-10 | Same idempotency key with changed snapshot | Conflict; no second operation |
| PCS-11 | CAYU ACK lost | Existing UNKNOWN/reconciliation path; no blind duplicate |
| PCS-12 | Receipt snapshot ID/digest mismatch | SCC rejects evidence |
| PCS-13 | Missing artifact/usage evidence | Not accepted |
| PCS-14 | CAYU reports success without acceptance | SCC remains pending review |
| PCS-15 | Runtime memory proposes institutional fact | Stays unaccepted until SCC review |


## 8.1 Authorization reference separation

The snapshot carries `request.baseline_approval_ref`, identifying the append-only approval of the exact Project Director baseline revision. This is **not** the execution preauthorization.

The existing CAYU opportunity task contract requires `authorization_ref` to refer to a preauthorization registered in CAYU's `ExecutionGovernanceStore`. SCC must obtain this reference through a trusted server-side `execution_authorization_ref_resolver` after the Snapshot digest is known and before the governed dispatch is submitted. The resolver receives the project/plan/task/principal/action/request/idempotency identities, snapshot ID/digest, baseline approval reference and expiry. Client-supplied `authorization_ref` values are rejected/not accepted as authority.

The dispatch payload therefore contains both:
- `baseline_approval_ref`: exact SCC baseline approval bound into the snapshot.
- `authorization_ref`: exact CAYU execution preauthorization returned by the trusted resolver and registered with `ExecutionGovernanceStore`.

The existing `GovernedDispatchCoordinator` still performs its separate SCC authorization/policy decision. These three facts must not be conflated: project baseline approval, CAYU execution preauthorization, and SCC governed-dispatch authorization.

If no trusted CAYU preauthorization resolver is configured, SCC returns an unavailable/denied dispatch response and does not submit the task. No fallback or synthetic authorization reference is permitted.

## 9. Current status and blockers

**Specification:** this document defines Snapshot v1; it is not code or runtime evidence.

Existing SCC foundations observed on PR #7:
- persistent Project Director objectives and immutable plan revisions;
- accepted project memory with provenance and bounded Copilot retrieval;
- principal-owned Copilot sessions;
- governed dispatch with plan/task checks, policy authorization, durable idempotency and ambiguous-submission recovery;
- CAYU native IPC transport and SCC evidence-verification code.

Still required:
1. Make the project ACL lifecycle complete: trusted atomic owner bootstrap, governed grant/revoke and explicit migration of existing projects.
2. Finish and pass the Copilot/API ACL regression suite.
3. Implement a typed Snapshot v1 DTO, canonical serializer/digest, size/depth/expiry validation and deterministic constructor in SCC.
4. Map the snapshot into the existing dispatch payload without changing ownership of the task/worker runtime.
5. Extend the CAYU 0.28.0 IPC/worker contract to validate and echo snapshot ID/digest.
6. Extend the SCC evidence verifier and persisted receipt mapping to verify that exact snapshot.
7. Run contract tests against controlled runtimes and then the actual CAYU 0.28.0 deployment.
8. Complete the new-project ownership bootstrap, project baseline and memory/prompt/team source mapping before claiming universal project lifecycle coverage.

No claim of CAYU 0.28.0 deployment E2E, successful test run or production authorization is made by this specification.

## 10. Implementation evidence — 2026-12-22

The SCC branch `feat/copilot-http-integration-hardening` now contains:
- immutable Project Director baseline revisions and append-only baseline approvals with a persistent `approval_ref`;
- a typed Snapshot v1 builder using the canonical SCC project, objective, published plan, task, accepted-memory candidate/acceptance-lineage and source registries;
- explicit ACL enforcement before construction;
- canonical JSON serialization and SHA-256 digest verification;
- a governed dispatch route that constructs the snapshot inside SCC and binds it into the existing operation payload/idempotency digest;
- a receipt verifier that checks exact snapshot ID/digest/version and the persisted operation identity;
- a server-side preauthorization resolver contract for CAYU `ExecutionGovernanceStore`, with fail-closed behavior if no resolver is configured.

A GitHub Actions run on the SCC branch validated the earlier Snapshot builder/ACL implementation together with the existing native CAYU IPC/authority suite. Subsequent changes separating baseline approval from CAYU execution preauthorization and introducing the resolver contract are **not covered by that earlier green run**; a new run is required for the current head.

**Known integration blocker:** the resolver is an explicit injection boundary and its unit contract is tested, but no verified adapter to the deployed CAYU 0.28.0 `ExecutionGovernanceStore` is claimed yet. Until that adapter is wired and tested, production `opportunity.evaluate` Snapshot dispatch fails closed with 503. No execution is sent without a real preauthorization reference.

The Snapshot currently supports the `opportunity.evaluate` action only. It is not yet the universal project lifecycle payload for every task type.


## 11. CAYU 0.28.0 authorization boundary correction — 2026-12-22

This correction supersedes any wording in this document that describes `ExecutionGovernanceStore` as a CAYU component.

The inspected CAYU `v0.28.0` source does **not** define an `ExecutionGovernanceStore`. SCC owns that store and its `ExecutionAuthorization` / `DispatchIntent` records. The SCC API's server-side `execution_authorization_ref_resolver` must resolve an already-issued SCC authorization; it must not mint a new ALLOW decision and must not call a nonexistent CAYU store.

CAYU 0.28.0 does provide `ToolCallPreauthorizationStore` and `ToolCallPreauthorization`. Those records authorize one exact tool call for one task, bound to tool name, arguments digest, optional agent identity, authorized actor and single-use state. They are not task-dispatch or project-execution approvals. They remain CAYU's native runtime control and do not replace SCC's authorization.

The native SCC-CAYU IPC adapter uses CAYU's existing `TaskTypeSpec`, `TaskCreate` and `TaskStore.create_task_operation` contract. Its task input is the `scc` envelope (operation/project/task/actor/action/payload digest) plus the opaque `request` object. The Project Context Snapshot belongs inside that request payload; no CAYU database sharing or new CAYU authorization subsystem is required.

Remaining verification: prove that the deployed CAYU worker persists and returns the exact Snapshot identity/digest in the operation result/receipt, and prove the complete live IPC dispatch/reconciliation path. Do not describe CAYU receipt echo as implemented until that E2E evidence exists.


## 12. SCC authorization lookup and policy binding — 2026-12-22

The API now derives a deterministic policy context from Snapshot v1 (`snapshot_id`, `snapshot_digest`, `baseline_approval_ref`, and accepted `context_items`). That exact context is passed to the SCC authorization-reference resolver and included in the governed payload, so `opportunity_request_digest` can bind the prior approval to the Snapshot that will be executed.

When no custom resolver is injected, the API uses the existing SCC `ExecutionGovernanceStore.find_authorization` lookup through the configured governed-dispatch coordinator. The lookup is read-only and returns only one active ALLOW authorization matching project, plan, task, principal and exact request digest. Missing, expired, revoked or ambiguous approvals fail closed; the lookup never creates an approval.

`OpportunityEvaluationPolicy` now accepts only its seven required fields plus the explicitly enumerated Snapshot metadata fields. Unknown payload fields remain denied. A test covers this Snapshot-bound policy payload shape.
