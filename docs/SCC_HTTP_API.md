# SCC HTTP API — initial service boundary

Status: implemented, local tests NOT_RUN.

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

This is a first internal service boundary, not a public internet deployment. It has one shared service token, no user sessions, no RBAC/tenant model, no rate limiting, no TLS implementation, and no secret rotation mechanism. Deploy only behind a trusted network/TLS reverse proxy with secrets injected at runtime. Do not expose it directly to the public internet.

## WSGI integration

The app factory is `scc_core.api.create_app(service, bearer_token)`. A deployment entrypoint/server supervisor is not included yet. Do not run the module directly; compose it into the SCC service process once deployment configuration and identity policy are implemented.
