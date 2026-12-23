# Phase 3 — Technical validation evidence

Date: 2026-12-23

## Scope

This report records validation of the SCC Snapshot v1 / governed-dispatch reconciliation branch. It does not claim production readiness or an end-to-end SCC-to-CAYU 0.28.0 acceptance.

Validated head: `fe18d7d822621397c8358a93c37f08cd9d36939e`

## Executed controls

| Control | Result | Evidence |
|---|---|---|
| Python static analysis | PASS | Ruff `--select F821` on the changed SCC modules and tests; all checks passed |
| Bytecode compilation | PASS | `compileall -q src/scc_core examples/run_dual_gpu_opportunity.py` |
| Copilot, Snapshot, project ACL, MotorRegistry, policy-scope and reconciliation suite | PASS | 136 passed; 5 subtests passed |
| Governed authority, native CAYU IPC contract, evidence verifier and opportunity evidence suite | PASS | 65 passed |
| Legacy CAYU 0.27.0 bootstrap test | EXCLUDED | Removed from active test collection; retained disabled under quarantine |
| Legacy CAYU 0.27.0 embedded integration | QUARANTINED | Original files preserved under `quarantine/cayu-0.27.0/`; no files remain under active `integration/cayu/` |

CI run: https://github.com/YvanCastilloQuezada/SCC/actions/runs/51446112977

Total executed pytest cases reported by the two CI groups: 201 passed, plus 5 subtests. No skipped tests were reported by these two groups.

## Static-analysis boundary

Ruff is currently restricted to undefined-name detection (`F821`) for the reconciled files. This caught and led to correction of an actual defect: `execution_authorization_ref_resolver` was referenced inside `_route` without being passed into that function. The resolver is now an explicit keyword-only parameter propagated from `create_app` at the Snapshot dispatch call.

This is not a claim that every Ruff rule, type checker, security scanner, or whole-repository lint rule passes.

## Remaining acceptance blockers

The CI success validates the selected SCC compilation and test suites. It does not close the following integration contracts:

1. Snapshot authorization must bind the approved motor explicitly; checking the principal's current workload-to-motor binding at dispatch is not equivalent to persisting the approved motor in the authorization.
2. The public CAYU 0.28.0 scoped HTTP `POST /tasks` route calls `ScopedTaskAccess.create` → `TaskStore.create_task`; it does not expose the native `TaskCreationOperation` receipt/replay path.
3. A supported authenticated CAYU host admission boundary must bind SCC intent, authorization, digest and stable operation identity to native durable task creation without cross-database access or private-store bypass.
4. A live E2E test must prove SCC API → CAYU 0.28.0 host admission → native task creation/worker → durable receipt → SCC evidence readback, including ambiguous retry and conflicting replay.

## Phase 3 status

**SCC branch CI validation: PASS for the controls listed above.**

**Overall SCC-CAYU Phase 3 acceptance: NOT YET PASSED.** The blockers above are integration-contract gaps, not failures of the executed SCC CI suite. No merge or production activation is authorized by this report.
