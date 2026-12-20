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

| GET | `/v1/projects/{project_id}/contradictions?status=&limit=&offset=` | Paginated contradiction review cases for one project; optional status: PENDING_REVIEW or REVIEWED |
| GET | `/v1/projects/{project_id}/contradictions/{case_id}/dossier` | Read-only contradiction provenance dossier, strictly scoped to the supplied project and case |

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


## SCC-CAYU machine authorization and dispatch-intent API

All endpoints below require the SCC service bearer token configured on the SCC API. They are machine-to-machine control-plane endpoints; they do not accept an actor ID from a request body as authenticated identity.

### Read-only verification

- `GET /v1/execution-authorizations/{authorization_id}`
  - Returns the minimal verification projection: authorization ID, project, plan, task, decision, policy version, limits, request digest, decision/expiry timestamps and revocation timestamp.
  - Does not expose the principal ID or free-text revocation reason.
- `GET /v1/execution-dispatch-intents/{intent_id}`
  - Returns the durable intent identity, authorization reference, project/plan/task scope, SCC-assigned `motor_id`, idempotency key, request digest, state, fencing token, attempt number and runtime identity.

CAYU uses these endpoints to verify the exact task before model execution. Missing, expired, revoked, mismatched or unavailable authorization state must fail closed.

### Fenced dispatch lifecycle

All four lifecycle mutation routes require both the SCC service bearer token
and a trusted AuthenticatedPrincipal from the configured principal_resolver.
The principal must carry the dedicated execution:worker permission and a
verified motor_id assigned by SCC. Every dispatch intent stores its
authoritative motor binding at creation. SCC compares the authenticated
principal's motor_id with the persisted intent motor_id before any lifecycle
mutation. Missing or mismatched bindings fail closed. The resolver must
authenticate the workload credential before injecting the principal; a
request-body worker label or the shared service bearer alone is not an identity
credential.

Legacy intents migrated without a motor_id remain unclaimable through these
routes until SCC explicitly reauthorizes/rebinds them. No default motor is
inferred from a worker name, endpoint, GPU, or request body.

The effective worker_id is derived from the verified principal.principal_id.
For wire compatibility, the body still contains worker_id, but SCC treats it
only as an assertion and rejects the request unless it exactly matches the
authenticated principal. SCC never forwards the body value as the effective
worker identity. Dispatch permission (execution:dispatch) does not imply
worker permission (execution:worker).

CAYU's adapter uses these operations on the same durable intent:

- `POST /v1/execution-dispatch-intents/{intent_id}/claim`
  - Body: `worker_id`, `lease_seconds`.
- `POST /v1/execution-dispatch-intents/{intent_id}/claim-submission-recovery`
  - Body: `worker_id`, `lease_seconds`. Only valid for an ambiguous submission that has not yet persisted a runtime identity.
- `POST /v1/execution-dispatch-intents/{intent_id}/submission-started`
  - Body: `worker_id`, `fencing_token`.
- `POST /v1/execution-dispatch-intents/{intent_id}/runtime-submission`
  - Body: `worker_id`, `fencing_token`, `runtime_name`, `runtime_execution_id`, `status`.

SCC validates the current claim owner, fencing token and unexpired lease before recording a runtime identity. A stale worker cannot overwrite the current attempt. Runtime identity is persisted once.

### Authority boundary

SCC creates the authorization and dispatch intent and owns the decision ledger. CAYU claims the intent and creates the deterministic native task only after the fenced lifecycle succeeds. CAYU's adapter does not create, renew, revoke or approve authorizations.

The legacy `POST /v1/operations/dispatch` endpoint remains a separate general-purpose SCC operation API and requires a trusted `AuthenticatedPrincipal` with `execution:dispatch` and an SCC-verified `motor_id`. The motor binding is included in the canonical governed-dispatch digest, persisted on the dispatch intent, and checked on idempotent retries; it is never accepted from the request body. It is not a substitute for the SCC-CAYU opportunity dispatch-intent protocol. No direct `/dispatch` shortcut is exposed on the intent resource.


### Principal-authorized dispatch to CAYU

- `POST /v1/execution-dispatch-intents/{intent_id}/dispatch`
  - Requires the SCC API bearer token and a trusted `AuthenticatedPrincipal` with `execution:dispatch`.
  - The request body is limited to `project_id`, `plan_id`, `scc_task_id`, `request_id`, `authorization_ref`, `request_digest`, `idea` and `context`.
  - SCC checks the durable intent and authorization scope, ALLOW decision, expiry, revocation state and canonical request digest before making the CAYU call.
  - SCC adds the path-bound `dispatch_intent_ref` and the persisted SCC-assigned `motor_id`; callers cannot override either value. It sends the request to the configured CAYU machine route using `CAYU_SCC_DISPATCH_URL` and `CAYU_SCC_DISPATCH_TOKEN`.
  - A previously submitted intent with a persisted runtime ID returns that same identity; it does not create a replacement task.
  - A CAYU receipt with a mismatched intent, missing task ID or non-SUBMITTED status is treated as runtime-unavailable and must be reconciled, not blindly retried under a new intent.

The human/service principal authorizes the dispatch at SCC. CAYU then claims the same intent with a fencing token, creates the deterministic native task and records the returned runtime identity through the machine lifecycle endpoints above.


### CAYU opportunity task and artifact readback transport

The SCC integration branch now contains `CayuOpportunityHTTPTransport`, a read-only HTTP client for the machine routes exposed by the CAYU application:

- `GET /app/internal/scc/opportunity-evaluations/{cayu_task_id}`
  - Returns the exact CAYU task identity, task type, terminal/running status, immutable input, SCC correlation metadata, and durable task result.
- `GET /app/internal/scc/opportunity-evaluations/{cayu_task_id}/artifacts/{artifact_id}`
  - Returns the exact receipt-bound artifact bytes as base64 plus its metadata and SHA-256 digest.
  - CAYU verifies the receipt's task ID, artifact ID and ArtifactStore ID before reading.
  - The transport decodes the bytes and independently checks the content digest.

Configuration for the SCC client:
- `CAYU_SCC_READBACK_BASE_URL`: CAYU application base URL ending in `/app`.
- `CAYU_SCC_DISPATCH_TOKEN`: same machine credential used for the authenticated dispatch route.
- Remote deployments must use HTTPS; plain HTTP is accepted only for loopback or explicit internal-network opt-in.

### Fenced opportunity reconciliation

- `POST /v1/execution-dispatch-intents/{intent_id}/reconcile`
  - Requires the SCC API bearer token and a trusted `AuthenticatedPrincipal` with the dedicated `execution:reconcile` permission.
  - Accepts an empty JSON object only; the intent identity and runtime task ID come exclusively from SCC's durable records.
  - Reads the exact CAYU task and receipt-bound artifact through `CayuOpportunityHTTPTransport`.
  - Verifies the task identity, authorization and dispatch-intent scope, five-phase dossier structure and component digests, publication receipt, artifact metadata and exact bytes, plus measured usage for all five model sessions.
  - Claims reconciliation through SCC's lease/fencing lifecycle. The budget remains held as UNKNOWN until evidence is verified.
  - Calls `BudgetLedger.reconcile_execution`, which commits the terminal dispatch-intent state, budget settlement and append-only governance/budget events in one SQLite transaction. Retries with identical evidence are idempotent; stale fencing claims are rejected.

Configuration:
- `CAYU_SCC_READBACK_BASE_URL`: CAYU application base URL ending in `/app`.
- `CAYU_SCC_READBACK_TIMEOUT_SECONDS`: optional positive HTTP timeout (default 15).
- `CAYU_SCC_READBACK_ALLOW_HTTP_INTERNAL=true`: explicit opt-in for non-loopback internal HTTP only.
- `CAYU_SCC_DISPATCH_TOKEN`: shared machine credential accepted by CAYU dispatch and readback endpoints.

The reconciliation endpoint is an authenticated on-demand operation. It is not a background poller and does not prove a live production execution. Failed/cancelled executions or incomplete evidence remain UNKNOWN for governed exception handling; SCC must not interpret missing usage as zero.
