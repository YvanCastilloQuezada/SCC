# F0 — Runtime comparison: Cayu vs LangGraph

## Scope and pinned sources

This is a source-level comparison of the exact commits previously cloned for SCC F0. It is not a benchmark, security certification, or substitute for the local qualification evidence.

| Candidate | Repository | Pinned commit | Package/version | Declared license |
|---|---|---|---|---|
| Cayu | https://github.com/cayu-dev/cayu | `5f3fc996a87376cbdae3e32df09d515582d8a3ea` | `cayu 0.27.0` | Apache-2.0 |
| LangGraph | https://github.com/langchain-ai/langgraph | `5bb7f06ed48dbf032e1d072de27cbcf4f2c6d5a1` | `langgraph 1.3.3` | MIT |

The license declarations above were checked against each pinned source tree's license file and package metadata. This is a technical inventory, not legal advice. SCC's own license remains undecided.

## Direct dependency footprint

### Cayu base package

The pinned `pyproject.toml` declares these base runtime requirements:

- `anyio>=4.14.2`
- `certifi>=2026.10.19`
- `cryptography>=42`
- `httpx>=0.27`
- `jsonschema>=4.23`
- `pydantic>=2.12`
- `referencing>=0.35`
- `typing-extensions>=4.14.1`
- `tzdata>=2024.0` on Windows

Cayu declares substantial optional extras for server, PostgreSQL, OIDC, egress, files, telemetry, AWS, Vertex, E2B, browser tooling, and external-agent SDKs. These must be selected individually; SCC should not install `cayu[all]` by default. The `dev` extra is development/test tooling, not a runtime requirement. The `all` aggregate deliberately excludes browser tooling and vendor SDK extras.

The pinned Cayu source tree contains `LICENSE`, `NOTICE`, `SECURITY.md`, and dashboard third-party license notices. The NOTICE specifically states that the packaged dashboard contains third-party software and points to its bundled third-party license inventory.

**Dependency limitation:** the pinned Cayu tree did not expose a root `uv.lock` in the inspected repository tree. Its declared direct requirements are therefore not a reproducible, complete transitive SBOM. The exact locally installed wheel hash is recorded in the separate focused qualification report, but a dependency inventory for that environment still requires exporting the installed environment (for example, `pip inspect --local` or an equivalent SBOM) and reviewing every installed distribution's license.

### LangGraph package

The pinned `libs/langgraph/pyproject.toml` declares:

- `langchain-core>=1.4.7,<2`
- `langgraph-checkpoint>=4.3.0,<5.0.0`
- `langgraph-sdk>=0.4.16,<0.5.0`
- `langgraph-prebuilt>=1.1.3,<1.2.0`
- `xxhash>=3.5.0`
- `pydantic>=2.7.4`

LangGraph has a package-level `uv.lock` and a broader multi-package repository with separately versioned checkpoint, SDK, prebuilt and CLI components. The package-level lock is not, by itself, a lock for every optional integration or the whole LangChain ecosystem.

## Architectural comparison against SCC requirements

| SCC requirement | Cayu evidence | LangGraph evidence | F0 assessment |
|---|---|---|---|
| Durable sessions and restart recovery | Integrated session stores, events, checkpoints, resume and task workers are first-class runtime concepts; local focused recovery tests passed | Stateful graph execution and checkpoint packages are first-class; durable orchestration is available through LangGraph ecosystem | Both viable; Cayu has more directly aligned integrated runtime semantics in the qualified package |
| Human approval and controlled side effects | Tool policies, approval state, effect identity and recovery are built into runtime | Interrupt/resume and human-in-the-loop patterns are available through graph execution/checkpointing | Both viable; semantics and recovery guarantees still require SCC contract tests |
| Agent execution and tools | Python-native agent/tool runtime, MCP adapters, subagents | Graph nodes, state transitions, tool nodes and graph composition | Different abstractions; Cayu is a runtime/harness, LangGraph is graph orchestration |
| Budget and usage accounting | Budget limits and usage accounting are explicit runtime concepts; focused acceptance exercised accounting, but no operational price book was configured | Usage/cost can be handled at application/provider layers; not equivalent to Cayu's integrated budget contract | Cayu closer to SCC's initial execution-control requirement |
| Workspaces and command execution | Runner abstraction and multiple backends; explicit caveat that LocalRunner is not a sandbox and ordinary Docker is not a secure hostile-code boundary | Execution environment is generally application/tool-node responsibility; separate sandboxing required | Neither removes SCC's need to own and validate an isolation boundary |
| API/MCP integration | MCP is an integration adapter; Cayu server is optional | LangGraph ecosystem has SDK/API deployment options; MCP is generally integrated via tools/adapters | SCC should own its API/MCP gateway either way |
| Runtime replacement | Public runner/provider/tool seams, but deeper integration still creates coupling | Graph API and checkpoint integrations are their own abstraction surface | Both require SCC-owned adapter and anti-corruption layer |
| Qualification evidence available to SCC | Local focused qualification documented: 7 runtime acceptance cases, 4 order-support tests, 19 focused fresh-process cases | No equivalent SCC-local qualification was recorded in this F0 audit | Cayu has stronger current evidence, not necessarily universal superiority |

## Security and sandbox finding

Cayu's own source documentation is explicit:

- Native Python tools execute inside the trusted application process.
- `ToolPolicy` gates invocation; it is not an OS isolation boundary.
- `LocalRunner` executes on the trusted host and is not sandbox isolation.
- Ordinary Docker is not presented as a secure untrusted-code boundary.
- Hardened runner configurations and platform-specific isolation must be configured and independently validated.

This aligns with SCC's requirement that the core own the authorization and evidence boundary. It also means **Cayu is not a substitute for SCC's sandbox design**.

The existence of Cayu's Docker, E2B, Lambda MicroVM, Kubernetes and Linux confinement integrations does not certify any particular SCC deployment configuration. SCC must select and test the actual backend and threat model.

## Provisional recommendation

**Advance Cayu as the primary experimental runtime adapter candidate. Do not approve it as SCC's final or production runtime yet.**

Reasons:
1. It has passed the current focused local qualification at a pinned version and source commit.
2. Its built-in durable execution, approvals, budgets, usage, task lifecycle and recovery map closely to SCC's initial runtime requirements.
3. Its Python API and runner/provider seams allow SCC to keep the provider behind an adapter.
4. The compared LangGraph package is a strong graph orchestration framework, but it is not a like-for-like substitute for all the integrated runtime contracts SCC is currently evaluating.
5. LangGraph has not yet been run through the same SCC-focused qualification battery, so the evidence comparison is asymmetric.

This is a provisional engineering recommendation, not a claim that LangGraph is inferior or that Cayu is secure by default.

## F0 status after this comparison

| Work item | Status |
|---|---|
| Pin candidate source revisions | PASS |
| Verify candidate package license declarations | PASS (package-level source inventory) |
| Record direct dependency declarations | PASS |
| Complete transitive dependency/SBOM license audit | NOT_RUN |
| Cayu focused runtime qualification | PASS (focused scope only) |
| Equivalent LangGraph qualification | NOT_RUN |
| Production sandbox/isolation validation | NOT_RUN |
| SCC runtime adapter implementation | NOT_RUN |
| Final runtime adoption ADR | NOT_DECIDED |

## Required next work

1. Export the actual Cayu qualification environment's installed distributions and produce a machine-readable SBOM/license report.
2. Decide the minimal Cayu extras required for SCC F1; do not install the aggregate extra.
3. Run a bounded LangGraph proof-of-concept against the same SCC-owned contract tests if it could change the decision; otherwise record the reason for deferring that work.
4. Define and test the selected execution isolation backend independently of Cayu.
5. Implement the SCC-owned runtime adapter only after the interface contract is frozen.
6. Keep this candidate decision provisional until restart, approval, idempotency, cancellation, tool-effect and sandbox tests pass at the SCC boundary.

## Evidence sources

- Cayu pinned `pyproject.toml`, `LICENSE`, `NOTICE`, `SECURITY.md`, and `docs/build-a-runner.md` at the source commit above.
- LangGraph pinned `libs/langgraph/pyproject.toml`, `libs/langgraph/LICENSE`, and `libs/langgraph/uv.lock` at the source commit above.
- SCC local focused qualification report: `docs/qualification/CAYU_0.27.0_FOCUSED.md` in PR #1.
