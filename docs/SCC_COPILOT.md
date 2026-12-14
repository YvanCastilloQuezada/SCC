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
- Read-only tools: `scc.list_projects`, `scc.list_tasks`,
  `scc.list_operations`, `scc.list_objectives`,
  `scc.list_plan_revisions`, `scc.get_plan_tasks`.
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
2. Wire a production trusted identity provider into the principal resolver and validate session isolation.
3. Validate the Copilot HTTP session routes against a live model endpoint.
4. Add proposal → authorization → approval → execution flows using SCC governance.
5. Extend memory with provenance and project-scoped authorization after the project access policy exists.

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
invoking the model. Project IDs are not accepted when creating Copilot sessions
until project-level authorization is available.

The resolver is only an integration seam. The shared `AuthenticatedPrincipal`
type is a verified-claims contract, not a credential verifier or identity
provider. The HTTP layer rejects untyped strings and requires
`copilot:use`. A production identity provider, credential/session lifecycle,
revocation, permission issuance, and tenant/project authorization are not
implemented by this change. Never populate the principal from an untrusted
HTTP header or request body.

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
`http://127.0.0.1:8080/v1`; the actual port and model identifier must match
the server configuration. No provider is contacted during unit tests.

The gateway sends tool definitions using the OpenAI function-tool shape and
returns normalized `ModelTurn` objects. SCC executes only its local allowlist.
The adapter itself has no access to SCC services or Cayu.

## Project Intelligence (read-only)

Copilot can inspect Project Director records through the three read-only tools
listed above. Objective and plan-revision queries are bounded to 100 records
per page. Plan task retrieval returns the persisted topological order and
dependency relationships. These tools do not create objectives, revise plans,
publish plans, change tasks, authorize execution, or dispatch runtime work.

The Project Director store is opened against the same SQLite database used by
the SCC core store. For in-memory or nonstandard stores, callers may inject an
explicit `director_store`; otherwise those tools are not exposed.

## Persistent session memory

Module: `scc_core.copilot_memory`.

- `CopilotMemoryStore` persists sessions and user/assistant messages in the
  same SCC SQLite database.
- Every session is owned by a `principal_id` supplied by trusted middleware;
  every read and write checks that owner.
- Sessions may be associated with an existing SCC project.
- Messages are append-only and limited to the user/assistant roles. System
  instructions and tool-call protocol messages are never persisted.
- History retrieval is capped at 20 messages; session listing is paginated.
- Message appends support per-session idempotency keys.
- Sessions can be archived; archived sessions reject further messages.
- `SCCCopilotSessionService` loads prior history, persists the user turn,
  invokes Copilot, and persists the assistant response.

This is a persistence primitive, not an authentication system. The principal
must be established by a trusted caller. The database currently stores message
content as plaintext; filesystem/database access controls and a formal
retention/deletion policy remain deployment requirements. A failed model call
may leave the user's message persisted without an assistant response; a later
turn can continue from that history.
