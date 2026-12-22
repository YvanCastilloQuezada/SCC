# SCC–CAYU 0.28.0 native IPC integration runbook

## 1. Ownership and boundary

SCC is the sole authority for principal identity, project and plan scope,
authorization, policy, token budgets, dispatch, reconciliation and acceptance.
CAYU 0.28.0 owns task persistence, worker leases, agent/workflow execution,
session recovery and ArtifactStore publication.

The only supported integration is the native Unix IPC boundary. SCC does not maintain an embedded CAYU application, HTTP adapter, vendored runtime or compatibility runtime. The CAYU server and worker live exclusively in the separate `SCC-CAYU` repository.

The SCC implementation is on branch
`feat/copilot-http-integration-hardening` and is not merged into its base
branch. The CAYU implementation is on branch
`feature/opc-agent-catalog-v1`. A passing unit suite is not proof of live
GPU or full cross-repository operation.

## 2. Runtime process configuration

Run the CAYU IPC server and worker as separate processes from the
`cayu-app` directory in the SCC-CAYU checkout. Use the same Unix account
for CAYU and SCC.

Gateway terminal:

```bash
cd /path/to/SCC-CAYU/cayu-app
export CAYU_IPC_SOCKET="$HOME/.local/run/scc-cayu/opportunity.sock"
export CAYU_IPC_ALLOWED_UID="$(id -u)"
uv run --no-sync python -m integrations.ipc_server
```

Worker terminal:

```bash
cd /path/to/SCC-CAYU/cayu-app
uv run --no-sync cayu worker opportunity
```

The gateway creates the socket parent directory with owner-only permissions
and creates the socket with mode 0600. The peer UID must equal the configured
UID. This is account-level isolation: every process running under that UID can
connect. Use a dedicated service account before production.

The gateway and worker must use the same `CAYU_DATABASE_URL` or the same
CAYU local database. The artifact reader uses the local environment's
registered ArtifactStore. The IPC artifact response is capped at 512 KiB.

## 3. SCC configuration

Set the SCC service environment to the exact same socket path:

```text
CAYU_IPC_SOCKET=/home/<service-user>/.local/run/scc-cayu/opportunity.sock
```

Build the native client:

```python
from scc_core.cayu_native_integration import build_native_cayu_scc_integration

integration = build_native_cayu_scc_integration(
    store,
    policy=opportunity_policy,
    execution_enabled=False,
)
```

The default is deliberately fail-closed. Do not set
`execution_enabled=True` until the authorization callback and token budget
are connected to authoritative SCC data.

## 4. Dispatch policy

Use `OpportunityEvaluationPolicy` only for the action
`opportunity.evaluate`. It requires:

- A positive, explicit total token reservation.
- Exact project, plan and task identity in the payload.
- A non-empty `authorization_ref`.
- An `authorization_ref_verifier` callback that checks the reference against
  SCC's actual approval source, bound to project, plan, task, principal and
  request digest.

The SCC branch now provides
`build_execution_authorization_verifier(governance_store, required_max_tokens=...)`.
It reads the referenced record from `ExecutionGovernanceStore` and fails closed
unless the record is ALLOW, unexpired, unrevoked, bound to the exact project,
published plan, task, principal and canonical opportunity request digest, and
contains both `allowed_actions=["opportunity.evaluate"]` and a sufficient
`max_tokens` ceiling.

The reference record's digest is computed by
`opportunity_request_digest` over project, plan, SCC task, request ID, idea
and context. It deliberately excludes `authorization_ref` to avoid a
self-referential digest. The human owner must explicitly authorize this record
before dispatch. The governed dispatcher then writes its own operation-bound
execution authorization and budget reservation. These are distinct records:
the first is the human approval reference; the second is the short-lived
runtime dispatch grant.

The repository includes
`examples/run_dual_gpu_opportunity.py`, which creates an isolated demo
database and published one-task plan, displays the exact scope and token
ceiling, and requires the local operator to type `AUTORIZO` before creating
the approval record and dispatching. It refuses to overwrite an existing demo
database. The principal ID is supplied by the operator; the script does not
authenticate that identity. It is a controlled local demonstration, not the
production authenticated SCC approval/API path.

The policy reserves tokens only. It does not reserve monetary cost because no
local GPU pricing model is configured. The reservation is a total workflow
budget, not the 2,048-token per-call generation cap. The workflow has five
model steps (three parallel assessments, Red Team and Integrator), and total
usage includes input and output tokens. Set the reservation only after the
complete workflow has been benchmarked under concurrent load.

## 5. Reconciliation and evidence

Wire the native integration's evidence verifier into
`CayuReconciliationAdapter`:

```python
reconciler = CayuReconciliationAdapter(
    runtime=integration.runtime,
    budget_ledger=budget_ledger,
    governance_store=governance_store,
    authority_resolver=operation_authority_resolver.resolve,
    evidence_verifier=integration.evidence_verifier,
)
```

Use the exact same file-backed SCC SQLite database for `SQLiteStore`,
`ExecutionGovernanceStore`, `BudgetLedger`, `ProjectDirectorStore`,
`GovernedDispatchCoordinator` and `OperationAuthorityResolver`. The
`build_native_cayu_scc_integration` constructor accepts the shared
`governance` store. Do not create stores pointing to different databases.

The reconciliation path must:

1. Resolve the runtime execution ID to exactly one persisted SCC operation.
2. Inspect the CAYU task using the SCC-resolved project, operation, task and
   actor identity.
3. Verify the SCC authorization chain and payload digest.
4. Read the artifact through CAYU IPC, not by reaching into CAYU's database or
   filesystem from SCC.
5. Recompute the exact content SHA-256 and canonical dossier digest.
6. Verify the five workflow usage records and their aggregate.
7. Settle the token reservation only when usage is complete and measured.
8. Leave the dossier in `PENDING_SCC_DECISION`; CAYU completion is not
   acceptance, funding approval or permission for external side effects.

If usage is incomplete, an artifact cannot be read, an identity differs, or
any digest fails, reconciliation must fail closed and must not settle the
reservation.

## 6. Required end-to-end qualification

Before enabling dispatch:

- [x] Connect `authorization_ref_verifier` to SCC's durable
      `ExecutionGovernanceStore` using the request-digest-bound verifier.
- [ ] Replace the demonstration's interactive owner approval with the
      authenticated SCC approval/API path used in production.
- [ ] Confirm the SCC operation digest equals the CAYU-verified digest.
- [ ] Confirm SCC persists `runtime_execution_id` before inspection.
- [ ] Run the committed dual-GPU demonstration through SCC dispatch, Unix IPC,
      CAYU worker and both configured local inference endpoints.
- [ ] Verify measured usage from all five steps.
- [ ] Verify SCC reads the exact artifact bytes and recomputes both digests.
- [ ] Verify token settlement and durable evidence references.
- [ ] Interrupt and restart the worker during a task; verify lease recovery,
      workflow replay and idempotent artifact handoff.
- [ ] Confirm human review remains required and no external side effect occurs.
- [ ] Run SCC and CAYU under a dedicated OS service account.

Until these checks pass, status is **implementation in progress; E2E not
qualified**.
