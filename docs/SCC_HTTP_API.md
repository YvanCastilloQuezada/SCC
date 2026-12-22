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

The route requires the shared SCC service bearer token, a trusted
`AuthenticatedPrincipal` with `copilot:use`, and an active project ACL grant
for the path project. A project identifier is only a scope selector; the
principal's OWNER/ADMIN/EDITOR/VIEWER grant is checked before returning data.
This is branch-scoped implementation and still requires execution of the ACL
test suite and production identity/deployment review.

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

The session API accepts an optional `project_id` only as a requested
scope. SCC resolves the principal through the trusted `principal_resolver`
and requires an active ACL grant before creating or listing a project-bound
session. The ACL is checked again before every turn, so revocation applies to
an already-open session. The client never supplies `principal_id`; identity
comes only from the verified principal. Knowing a project identifier is not
proof of access.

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

The dispatch route requires a trusted `AuthenticatedPrincipal` with
`execution:dispatch`, an active project grant at EDITOR or higher, a published
plan belonging to the project, and SCC's existing governed-dispatch coordinator.
The principal ID, not a client-supplied actor field, is passed to SCC. The
service rejects dispatch if governed dispatch is not configured or policy
does not authorize the request. Existing idempotency, durable intent,
submission recovery and evidence-verification controls remain in the owning
governed-dispatch path.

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

## Project access control (branch implementation)

The current integration branch adds `ProjectAccessStore` in the canonical SCC
SQLite database. It supports explicit OWNER, ADMIN, EDITOR and VIEWER grants,
deny-by-default checks, revocation, one active principal/project grant and
append-only access events.

Project-bound access rules:
- Copilot create/list/turn: trusted principal + `copilot:use` + active grant.
- Objective and plan reads: project membership at VIEWER or higher.
- Task creation and plan mutation/publish: project membership at EDITOR or higher.
- Governed dispatch: trusted principal + `execution:dispatch` + EDITOR or higher.
- Plan/objective IDs are resolved to their owning project before ACL evaluation.
- Unscoped project/task/operation/objective collections are denied.

**Provisioning limitation:** the legacy project-create route does not yet
atomically create the first OWNER grant. Existing projects require an explicit
ownership mapping and governed provisioning. No caller should be granted
ownership merely because they know a project ID. ACL management endpoints and
an atomic owner bootstrap operation remain pending.

This is source state on the open SCC PR branch. Tests are authored in
`tests/test_project_access.py` and `tests/test_scc_api_acl.py`; they are not
claimed as executed until a workflow result is available.
