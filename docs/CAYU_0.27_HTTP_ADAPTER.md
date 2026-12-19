> **LEGACY:** Este documento describe el binding HTTP de CAYU 0.27.0. No usar para CAYU 0.28.0. La integración vigente usa Unix IPC desde `src/scc_core/cayu_ipc.py`; consultar [SCC-CAYU 0.28.0 runbook](SCC_CAYU_INTEGRATION_RUNBOOK.md).

# Cayu 0.27.0 — SCC HTTP Adapter Binding

**Upstream revision:** `cayu-dev/cayu@5f3fc996a87376cbdae3e32df09d515582d8a3ea`  
**Upstream source files inspected:** `src/cayu/server/_task_catalog_routes.py`, `src/cayu/server/contracts.py`, `src/cayu/tasks/records.py`, and `docs/control-plane.md`.  
**Status:** API surface verified from source; local server integration NOT_RUN.

## 1. Verified control-plane operations

Cayu 0.27.0 exposes the declared-task control-plane API:

- `GET /api/task-types` returns `{ "task_types": [...] }`.
- `POST /api/tasks` accepts `{ "operation_id": "...", "type": "...", "input": {...} }` and returns `{ "task_id": "..." }`.
- `GET /api/tasks/{task_id}` returns task detail including `id`, `status`, `input`, `result` and error fields.

Task creation is not an arbitrary command endpoint. The Cayu host must register a `TaskTypeSpec` before serving. The declared specialist must also be registered. The server validates input against that declaration. The creation and replay routes are protected; SCC's transport uses a bearer token intended for a full-access operator identity.

The task creation handler derives a stable Cayu task identity from the operation ID and authenticated actor, and records the server-verified invocation origin. SCC must not attempt to supply or override Cayu's authenticated origin.

## 2. Status mapping

Cayu 0.27.0 `TaskStatus` values include:

- `pending`
- `waiting_dependencies`
- `waiting_group`
- `dependency_skipped`
- `claimed`
- `running`
- `paused`
- `blocked`
- `needs_attention`
- `completed`
- `failed`
- `cancelled`

SCC's current adapter maps only unambiguous states:
- `pending`, `waiting_dependencies`, `waiting_group` → `QUEUED`
- `claimed`, `running` → `RUNNING`
- `completed` → `SUCCEEDED`
- `failed` → `FAILED`
- `cancelled` → `CANCELLED`
- Other states → `UNKNOWN`, pending explicit policy mapping.

A Cayu task status never marks the SCC task as `DONE`. SCC must independently verify acceptance criteria and evidence.

## 3. SCC input envelope

The adapter wraps the original SCC task input:

```json
{
  "scc": {
    "operation_id": "op_...",
    "project_id": "prj_...",
    "task_id": "tsk_...",
    "actor_id": "actor",
    "action": "execute",
    "payload_digest": "sha256..."
  },
  "request": {
    "task-specific": "input"
  }
}
```

The configured Cayu `TaskTypeSpec.input_schema` must accept this envelope. The task handler should treat the `scc` block as correlation metadata, not as authority to expand permissions. Authorization remains in SCC and Cayu's own policies remain an additional enforcement layer.

## 4. Configuration boundary

`CayuHTTPTransport` accepts:
- `base_url`: scheme and host for the Cayu server.
- `api_prefix`: API mount prefix, default `/api`; configure `/cayu/api` when the deployment mounts the server under `/cayu`.
- `bearer_token`: full-access service/operator token, supplied at runtime from secret storage or environment.
- `task_type`: exact registered Cayu task type.
- Bounded HTTP timeout and response byte limit.

No token is stored in source, SQLite, task input or logs. The transport does not echo response bodies in errors.

## 5. Remaining integration requirements

1. Configure Cayu's `service` preset and register the SCC task type/handler.
2. Start and supervise Cayu's worker separately from the HTTP server.
3. Configure operator authentication and keep the endpoint on a trusted network.
4. Run contract tests against the installed Cayu 0.27.0 package and server.
5. Verify task creation, status readback, timeout ambiguity and restart recovery.
6. Preserve Cayu task IDs as external references; SCC operation IDs remain canonical.
7. Implement event/reconciliation polling or event subscription without duplicate dispatch.

## 6. Security limitation

A full-access bearer token grants broad authority within the Cayu deployment. It must be isolated to SCC's service process, rotated, and protected from agent/model context. This is a transport credential, not a substitute for per-operation SCC authorization. The Cayu server must be bound to a trusted interface and configured with explicit authentication; loopback development access is not a production deployment model.

## 7. Evidence status

The route and model contracts above were read from the exact upstream Cayu 0.27.0 source revision. No live HTTP request has been made to the user's Cayu server in this session. API behavior against the user's installed package, registered task catalog, auth setup and worker remains NOT_RUN.
