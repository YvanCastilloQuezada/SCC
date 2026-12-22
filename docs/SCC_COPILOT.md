# SCC Copilot — Foundation

Status: executable read-only orchestration with persistent sessions and principal-scoped HTTP transport. Production identity-provider wiring and live model validation remain pending.

## Responsibility

SCC Copilot is the conversational interface between a user and SCC Core. It
normalizes conversation context, asks a model to interpret the request, and
allows a bounded set of read-only tools to inspect SCC's canonical state.

The Copilot is not an authority layer. It cannot grant permissions, approve
work, change projects/tasks, dispatch operations, call Cayu, or mark work done.

## Implemented

Modules: `scc_core.copilot`, `scc_core.model_gateway`

- Provider-neutral `CopilotModel` protocol.
- `OpenAICompatibleModel`: standard-library HTTP adapter for OpenAI Chat Completions-compatible endpoints, including local llama.cpp servers.
- Explicit assistant tool-call and tool-result message roles, preserving call IDs across model turns.
- Bounded HTTP request/response sizes, timeout, optional bearer token, and strict provider response parsing.
- Normalized `ModelTurn` and `CopilotToolCall` contracts.
- `SCCCopilot.respond()` orchestration.
- Read-only tools: `scc.list_projects`, `scc.list_tasks`, `scc.list_operations`,
  `scc.list_objectives`, `scc.list_plan_revisions`,
  `scc.get_plan_tasks`.
- Tool allowlist, required-field/type/range validation, bounded history, bounded tool calls,
  and bounded tool-result payloads.
- Model sees only SCC tool contracts; no direct Cayu endpoint or runtime object.
- No new third-party dependencies.

## Not yet implemented

- Provider-specific extensions beyond the OpenAI-compatible chat-completions contract.
- Production trusted authentication provider and per-user/project permission mapping.
- Write-capable tools and approval UX.
- ChatGPT, CLI, or MCP transport integration.
- Streaming, cancellation, token/cost accounting, and model selection policy.

## Security boundary

The caller must authenticate the user before invoking the Copilot. The current
foundation deliberately exposes only read operations. Model output is untrusted:
tool names are allowlisted, unknown tools fail closed, and the model cannot
construct arbitrary Python calls. Tool output is also treated as untrusted data. Expected SCC domain errors are
returned as bounded tool errors rather than escaping the Copilot orchestration.

A model response is never evidence that an SCC mutation or runtime operation
occurred. All future write tools must call SCC domain services and governance;
they must never call Cayu directly.

## Next integration steps

1. Configure a real endpoint/model and validate live inference in the deployment environment.
2. Add human identity, membership, roles, and per-project authorization only
   after the construction-stage project isolation and governance model are stable.
3. Validate project-scoped Copilot HTTP sessions against a live model endpoint.
4. Add proposal → authorization → approval → execution flows using SCC governance.
5. Extend memory with provenance and project-scoped authorization after the project access policy exists.

## Application composition factory

Module: `scc_core.copilot_http`.

`create_copilot_http_app()` composes the existing SCC service, model adapter,
principal resolver, persistent Copilot memory, session service, and WSGI API.
It is the single construction point for a deployment that wants to expose the
Copilot HTTP routes without manually wiring those components.

The factory requires a file-backed SQLite database and uses the same canonical
database for Copilot sessions. If a memory store is injected, its resolved
database path must match the SCC store path. This prevents a deployment from
silently persisting chat history in a second, unrelated database.

The factory does not authenticate credentials. The supplied
`principal_resolver` remains a trusted middleware seam and must return an
`AuthenticatedPrincipal` only after successful credential verification.
The existing shared service bearer token is still required. No project ACL,
identity provider, rate limiting, token rotation, or production deployment
configuration is introduced by this factory.

Example construction:

```python
from scc_core.copilot_http import create_copilot_http_app
from scc_core.model_gateway import OpenAICompatibleModel

model = OpenAICompatibleModel(
    base_url="http://127.0.0.1:11800/v1",
    model="your-configured-model-id",
)

app = create_copilot_http_app(
    service,
    bearer_token,
    model=model,
    principal_resolver=trusted_principal_resolver,
)
```

The factory only exposes the existing read-only Copilot tool surface. It does
not add memory writes, approvals, operation dispatch, or Cayu access.

## HTTP session integration

The existing `scc_core.api.create_app()` accepts two optional Copilot
integration dependencies:

- `copilot_sessions`: an `SCCCopilotSessionService` backed by the same SCC
  SQLite database.
- `principal_resolver`: a trusted middleware callback that receives the WSGI
  environment and returns an `AuthenticatedPrincipal` from
  `scc_core.identity`, including verified subject, issuer, and permissions.

Routes are documented in `docs/SCC_HTTP_API.md`. The API requires its existing
service bearer token as well as a principal from the resolver. It rejects
client-supplied `principal_id` fields and checks session ownership before
invoking the model. Copilot sessions may now be bound to an existing SCC project with
`project_id`. This is project-data isolation for the construction stage,
not human authorization or an ACL. A session's project binding is persisted
and cannot be changed by a turn request. Session listing can be filtered by
`project_id`. A project-bound Copilot exposes only task, operation, and
objective reads pinned to that project; global project listing and
objective-ID/plan-ID cross-project lookups are not exposed in that scope.
Sessions without a project remain supported for backward compatibility.

The resolver is only an integration seam. The shared `AuthenticatedPrincipal`
type is a verified-claims contract, not a credential verifier or identity
provider. The current HTTP implementation still requires this integration
seam and `copilot:use`; construction-stage project isolation does not remove
that transport boundary. Human user management, credentials, key lifecycle,
membership, roles, and project ACLs are deferred. Never populate a principal
from an untrusted HTTP header or request body.

## Additional Copilot hardening

- Model turn content is bounded even when the model is requesting tools.
- Tool call IDs must be unique across one response exchange.
- HTTP session routes require both service authentication and trusted principal
  resolution; missing identity fails closed.
- Session listing, creation, turn handling, and archival remain principal-scoped.
- The Copilot still exposes read-only tools only. No write or runtime tool has
  been added.

## Model gateway configuration

Instantiate `OpenAICompatibleModel` with an API root ending in `/v1`, the
provider's model identifier, and an optional API key. The adapter appends
`/chat/completions`. For a local llama.cpp server, a typical API root is
`http://127.0.0.1:11800/v1`; the actual port and model identifier must match
the server configuration. No provider is contacted during unit tests.

The gateway sends tool definitions using the OpenAI function-tool shape and
returns normalized `ModelTurn` objects. SCC executes only its local allowlist.
The adapter itself has no access to SCC services or Cayu.

### Live runtime preflight and inference smoke test

A live, read-only diagnostic is provided at
`scripts/scc_model_gateway_smoke.py`. It loads the `SCC_MODEL_*` environment,
checks the exact model ID using `GET /models`, and then sends one plain
Chat Completions request with an empty tool list. It does not construct an SCC
service, read or write project data, persist a conversation, or call Cayu.

SCC uses `llama.cpp` / `llama-server` as its only supported model
runtime. Ollama and runtime autodetection/fallback are not supported.

The OpenAI-compatible HTTP adapter is only the transport client used by SCC
to communicate with `llama-server`; it does not imply support for multiple
runtime implementations.

Inspect the actual `llama-server` process and query its model catalogue before
configuring SCC. Do not assume a port, model alias, GGUF path, GPU, or context
size. The model identifier must match an exact `id` returned by
`GET /v1/models`.

For the current local deployment, the observed server is listening on
`127.0.0.1:11800`. This is deployment evidence, not a hard-coded default.

```bash
cd /home/arki/SCC || return 1

export SCC_MODEL_BASE_URL="http://127.0.0.1:11800/v1"
export SCC_MODEL_NAME="REPLACE_WITH_EXACT_LLAMA_SERVER_MODEL_ID"
export SCC_MODEL_TIMEOUT_SECONDS="120"
export SCC_MODEL_MAX_TOKENS="512"

.venv-scc/bin/python scripts/scc_model_gateway_smoke.py
```

A successful result must show both `STEP_1_CATALOG=PASS` and
`STEP_2_INFERENCE=PASS`. A catalogue pass alone is insufficient.

The model must be started and managed independently of SCC. SCC does not
start, stop, reconfigure, or supervise the external `llama-server` process.
Keep the model API bound to loopback unless a separately reviewed network
security design explicitly requires otherwise.

Tool calling is a separate acceptance gate. The active `llama-server` must
support the OpenAI-compatible function tool protocol and use a compatible
chat template. Validate actual `tool_calls` responses before enabling the
SCC HTTP Copilot flow. SCC still validates every tool against its own read-only
allowlist; the model cannot execute arbitrary Python or call Cayu.

The model API key is excluded from the configuration representation and is
never written to logs by this module. Supply secrets through the deployment
secret manager or process environment, not source control. Provider errors
are reduced to status/type messages; response bodies and credentials are not
exposed.

This preflight establishes endpoint reachability and advertised model identity;
the smoke test adds evidence of a successful plain-text inference. Neither
establishes tool-call compatibility, GPU readiness, model quality, production
authentication, project ACLs, or production security. Those remain separate
acceptance gates.

## Canonical project-memory contract (2026-12-21)

The detailed source map, physical tables, evidence lifecycle, CAYU comparison, security limits and remaining work are maintained in [SCC Project Memory and Copilot Contract](SCC_PROJECT_MEMORY_AND_COPILOT_CONTRACT.md). Read that document before extending Copilot or memory.

Important implementation boundaries:
- Copilot conversation history (`copilot_sessions`, `copilot_messages`) is not accepted project memory.
- Project-bound sessions provide data scoping, not a complete project-membership ACL. Production use requires trusted project authorization at session creation and every scoped access.
- Copilot retrieval is bounded lexical retrieval of accepted project records, not semantic search or a complete project context engine.
- Document ingestion produces PROPOSED candidates; only explicit human review/acceptance creates canonical memory.
- SCC does not vendor the CAYU runtime. The only supported runtime is CAYU 0.28.0 through the native IPC contract maintained in the SCC-CAYU repository.
