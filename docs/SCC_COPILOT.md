# SCC Copilot — Foundation

Status: first executable orchestration boundary; read-only SCC tools only.

## Responsibility

SCC Copilot is the conversational interface between a user and SCC Core. It
normalizes conversation context, asks a model to interpret the request, and
allows a bounded set of read-only tools to inspect SCC's canonical state.

The Copilot is not an authority layer. It cannot grant permissions, approve
work, change projects/tasks, dispatch operations, call Cayu, or mark work done.

## Implemented

Module: `scc_core.copilot`

- Provider-neutral `CopilotModel` protocol.
- Normalized `ModelTurn` and `CopilotToolCall` contracts.
- `SCCCopilot.respond()` orchestration.
- Read-only tools: `scc.list_projects`, `scc.list_tasks`,
  `scc.list_operations`.
- Tool allowlist, argument-key validation, bounded history, bounded tool calls,
  and bounded tool-result payloads.
- Model sees only SCC tool contracts; no direct Cayu endpoint or runtime object.
- No new third-party dependencies.

## Not yet implemented

- Concrete model gateway/provider adapter.
- Persistent conversation/session memory.
- Trusted user authentication and per-user permission mapping.
- Write-capable tools and approval UX.
- HTTP, ChatGPT, CLI, or MCP transport integration.
- Streaming, cancellation, token/cost accounting, and model selection policy.

## Security boundary

The caller must authenticate the user before invoking the Copilot. The current
foundation deliberately exposes only read operations. Model output is untrusted:
tool names are allowlisted, unknown tools fail closed, and the model cannot
construct arbitrary Python calls. Tool output is also treated as untrusted data.

A model response is never evidence that an SCC mutation or runtime operation
occurred. All future write tools must call SCC domain services and governance;
they must never call Cayu directly.

## Next integration steps

1. Implement and test a concrete model gateway adapter.
2. Add a trusted identity/session boundary.
3. Connect the Copilot to the SCC API/CLI transport.
4. Add proposal → authorization → approval → execution flows using SCC governance.
5. Add persistent conversation memory with provenance and project scoping.
