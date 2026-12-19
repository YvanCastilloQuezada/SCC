# SCC HTTP API — initial service boundary

Status: initial service API implemented; Copilot session routes added behind a trusted principal resolver. Deployment wiring and live integration tests remain pending.

## Purpose

Clients and copilots call SCC's API. SCC remains the authority for project/task state, authorization, operation identity and evidence. This API does not expose Cayu endpoints.

## Current routes

All routes require `Authorization: Bearer <SCC_SERVICE_TOKEN>`.

| Method | Route | Purpose |
|---|---|---|
| GET | `/health` | Process health |
| POST | `/v1/projects` | Create project |
| GET | `/v1/projects?limit=&offset=` | List projects |
| POST | `/v1/tasks` | Create task |
| GET | `/v1/tasks?project_id=&status=&limit=&offset=` | Query tasks |
| GET | `/v1/operations?project_id=&task_id=&status=&limit=&offset=` | Query operations |
| POST | `/v1/operations/dispatch` | Request authorized dispatch |
| GET | `/v1/execution-authorizations/{authorization_id}` | Read the canonical SCC execution authorization record for an internal trusted service |
| GET | `/v1/execution-dispatch-intents/{intent_id}` | Read the minimal dispatch-intent status for an internal trusted service |

| GET | `/v1/projects/{project_id}/contradictions?status=&limit=&offset=` | Paginated contradiction review cases for one project; optional status: PENDING_REVIEW or REVIEWED |
| GET | `/v1/projects/{project_id}/contradictions/{case_id}/dossier` | Read-only contradiction provenance dossier, strictly scoped to the supplied project and case |


## Execution authorization lookup

The read-only route
`GET /v1/execution-authorizations/{authorization_id}` returns the canonical
`ExecutionAuthorization` record from SCC's `ExecutionGovernanceStore`. It is
protected by the same SCC service bearer token as the other internal routes.
CAYU may use this route through its SCC authorization adapter to verify the
record's project, plan, task, decision, request digest, expiry and revocation
state before execution. The route does not create, renew, or revoke permissions.
A missing authorization returns `404 Not Found`; callers must fail closed on
any non-success response or inability to reach SCC. This shared bearer-token
boundary is intended for trusted internal service traffic only and must not be
exposed directly to untrusted clients.


## Dispatch intent status lookup

The read-only route
`GET /v1/execution-dispatch-intents/{intent_id}` returns the bounded status
projection of an existing SCC dispatch intent. CAYU uses it to ensure a task
was actually submitted through SCC's dispatch lifecycle and that the recorded
runtime identity matches the CAYU task being claimed. A task with no matching
intent, an intent not in `SUBMITTED`, or a mismatched runtime identity must not
start model inference. The route is protected by the SCC service bearer token.

## Project contradiction listing route

The listing returns `project_id`, an `items` array and pagination metadata
(`limit`, `offset`, `total`, `has_more`). Results are scoped to the path
project and ordered by case creation time and case ID. The optional status
filter accepts only `PENDING_REVIEW` or `REVIEWED`. This is a read-only query;
it does not stage new findings or change review state.

## Contradiction dossier route

The dossier endpoint returns the persisted contradiction case, its LEFT/RIGHT
evidence and source-revision checks, candidate and ingestion lineage, accepted
memory and its human acceptance event where present, the ordered human
contradiction-review events, and a normalized chronological `timeline` of
candidate recording, ingestion completion, memory acceptance and review events.
Timeline entries retain source timestamps and side association where applicable.
The endpoint performs read-only reconstruction;
it does not create or repair lineage, classify contradictions, or change review
or memory state. A case that cannot be fully reconstructed is returned with
explicit partial/missing provenance statuses.

The route requires the shared SCC service bearer token. It is not yet protected
by per-user project authorization: the project identifier is a scope selector,
not proof that an end user is entitled to read that project. Keep this endpoint
behind the same trusted internal service boundary. Project-level RBAC must be
implemented before exposing it to multi-user or public clients.

## Copilot session routes

The Copilot transport reuses the existing SCC WSGI application. It does not
create a second server or expose the model provider directly.

| Method | Route | Purpose |
|---|---|---|
| POST | `/v1/copilot/sessions` | Create a principal-owned session; body: `{"title":"..." }` |
| GET | `/v1/copilot/sessions?limit=&offset=` | List only the authenticated principal's sessions |
| POST | `/v1/copilot/sessions/{session_id}/turn` | Submit a user message and persist the exchange |
| POST | `/v1/copilot/sessions/{session_id}/archive` | Archive an owned session |

Copilot routes require both the existing SCC service bearer token and a
configured `principal_resolver` callback. The callback receives the WSGI
environment and must return an `scc_core.identity.AuthenticatedPrincipal`
created only after a trusted credential verifier has authenticated the caller.
The principal carries a stable subject, issuer, and immutable permission set;
the HTTP layer requires `copilot:use`. A plain string, missing principal, or
principal without that permission is rejected. SCC does not derive identity
from JSON fields, query parameters, or client-provided actor labels. Session
ownership is checked by the persistent memory store before the Copilot model
is invoked.

The session API deliberately does not accept `principal_id` or `project_id`
from the request body. Project association must wait until project-level
authorization exists; knowing a project identifier is not proof of access.

Example application composition:

```python
app = create_app(
    service,
    bearer_token=service_token,
    copilot_sessions=session_service,
    principal_resolver=trusted_authentication_middleware.resolve_principal,
)
```

The resolver shown is an integration contract, not an included identity
provider. Do not implement it by trusting a raw request header. The deployment
must authenticate the caller and inject the verified principal into the WSGI
environment before the SCC application is called.

## Project Director routes

| Method | Route | Purpose |
|---|---|---|
| POST | `/v1/objectives` | Create objective |
| GET | `/v1/objectives?project_id=&limit=&offset=` | List project objectives |
| POST | `/v1/objectives/{objective_id}/plans` | Create draft plan revision |
| GET | `/v1/objectives/{objective_id}/plans?limit=&offset=` | List revisions, newest first |
| GET | `/v1/plan-revisions/{plan_id}` | Read revision |
| GET | `/v1/plan-revisions/{plan_id}/tasks` | Read task dependencies |
| POST | `/v1/plan-revisions/{plan_id}/publish` | Publish immutable revision |

Plan creation body:

```json
{"tasks":[{"task_id":"tsk_...","priority":80,"depends_on":[]},{"task_id":"tsk_...","priority":60,"depends_on":["tsk_..."]}]}
```

All task IDs must exist in the objective's project. Plan endpoints persist and expose planning data only; they do not schedule or execute task waves.

## Dispatch example

```json
{
  "project_id": "prj_...",
  "task_id": "tsk_...",
  "action": "run_tests",
  "payload": {"command": "pytest"},
  "idempotency_key": "unique-client-operation-key"
}
```

The API assigns actor identity `scc-api-service` from the authenticated service boundary; it ignores any actor identity supplied in the body. This is intentionally a single-service identity, not yet end-user authentication or multi-tenant identity. Do not treat caller-provided labels as authenticated people.

The dispatch route calls SCCService. With the default deny-by-default authorizer, dispatch is rejected. A real policy/approval implementation must be configured before allowing execution. The API does not permit callers to bypass that check.

## Security properties and limitations

- Constant-time comparison for the configured bearer token.
- Missing/invalid token returns 401.
- Request body is capped at 1 MiB.
- JSON object bodies only.
- Bounded pagination is enforced by the store.
- Error responses do not return stack traces or provider response bodies.
- `Cache-Control: no-store` on responses.
- No token persistence in the SQLite database.

This is a first internal service boundary, not a public internet deployment. The API still has one shared service token and delegates end-user identity to an external trusted resolver; SCC does not yet provide an identity provider, RBAC/tenant policy, rate limiting, TLS termination, or secret rotation. Deploy only behind a trusted network/TLS reverse proxy with secrets injected at runtime. Do not expose it directly to the public internet.

## WSGI integration

The app factory is `scc_core.api.create_app(service, bearer_token)`. A deployment entrypoint/server supervisor is not included yet. Do not run the module directly; compose it into the SCC service process once deployment configuration and identity policy are implemented.


## Fenced dispatch submission lifecycle

The internal service API exposes the following bearer-authenticated transitions
for an existing dispatch intent:

- `POST /v1/execution-dispatch-intents/{intent_id}/claim` with
  `worker_id` and `lease_seconds`.
- `POST /v1/execution-dispatch-intents/{intent_id}/submission-started` with
  `worker_id` and `fencing_token`.
- `POST /v1/execution-dispatch-intents/{intent_id}/runtime-submission` with
  `worker_id`, `fencing_token`, `runtime_name`,
  `runtime_execution_id`, and normalized `status`. SCC verifies that
  the same live claim owner and fencing token that entered
  `SUBMISSION_STARTED` records the runtime identity; stale workers are rejected.
- `POST /v1/execution-dispatch-intents/{intent_id}/claim-submission-recovery`
  with `worker_id` and `lease_seconds`, only for an ambiguous prior submission
  whose exact runtime identity has not yet been recorded.

The caller must persist the returned fencing token and use it for the
submission-started transition. Once the intent reaches `SUBMISSION_STARTED`,
the caller must never create a different runtime identity. Recovery must retry
the same deterministic CAYU task ID and verify any existing CAYU task's type and
input before recording it. An intent with a recorded runtime identity must be
reconciled, not resubmitted.


## Opportunity request digest contract

For `scc.opportunity.evaluate`, the authorization and dispatch intent
`request_digest` is SHA-256 over UTF-8 JSON containing exactly these fields:
`project_id`, `plan_id`, `scc_task_id`, `request_id`, `idea`, and
`context`. A missing context is normalized to an empty object. JSON is
serialized with UTF-8, Unicode preserved, keys sorted, compact separators
(`,` and `:`), and non-finite numbers rejected. Transport fields such as
`authorization_ref`, `dispatch_intent_ref`, `request_digest`, and the CAYU
runtime task ID are excluded. CAYU recomputes this digest before contacting SCC;
any content change blocks execution.


## SCC-to-CAYU opportunity dispatch

A trusted SCC service may submit an authorized opportunity through
`POST /v1/execution-dispatch-intents/{intent_id}/dispatch`. The request body
contains exactly `project_id`, `plan_id`, `scc_task_id`, `request_id`,
`authorization_ref`, `request_digest`, `idea`, and `context`. SCC supplies
the path's intent ID as `dispatch_intent_ref` to CAYU.

The endpoint forwards to the configured CAYU machine route. CAYU claims the
intent with a fencing token, marks submission started, reserves the deterministic
runtime task ID in SCC as `SUBMITTED`, and only then creates the native CAYU
task. This ordering ensures a worker cannot see the task before SCC records the
matching runtime identity. If task creation fails after identity reservation,
the same deterministic task ID and immutable input are used for recovery.

Required SCC service environment:

- `CAYU_SCC_DISPATCH_URL`: complete CAYU route URL ending in
  `/app/internal/scc/opportunity-evaluations`.
- `CAYU_SCC_DISPATCH_TOKEN`: shared machine-to-machine bearer secret.
- `CAYU_SCC_DISPATCH_TIMEOUT_SECONDS`: optional positive timeout (default 10).
- `CAYU_SCC_DISPATCH_ALLOW_HTTP_INTERNAL=true`: explicit opt-in for non-loopback
  internal HTTP; HTTPS is preferred.

The CAYU process additionally requires `CAYU_SCC_DISPATCH_TOKEN` and the
existing `SCC_API_BASE_URL`, `SCC_API_BEARER_TOKEN`,
`SCC_API_TIMEOUT_SECONDS`, and `SCC_API_ALLOW_INTERNAL_HTTP` settings.
