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
    base_url="http://127.0.0.1:8080/v1",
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
- Sessions may be associated with an existing SCC project; the project ID is
  validated against the canonical projects table.
- Project-bound turns receive the persisted project ID, not a client-supplied
  per-turn value. The Copilot tool surface is reduced to project-scoped reads;
  attempts to pass another project ID are rejected.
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

## Structured project memory — first implementation

Module: `scc_core.project_memory`.

- `ProjectMemoryStore` stores project-scoped knowledge records in the canonical SCC SQLite database.
- Supported categories: `DECISION`, `FACT`, `CONSTRAINT`, and `NOTE`.
- Every record requires a source type and source reference. Optional source digests are validated as lowercase SHA-256.
- Records are append-only. A newer record may supersede one prior record in the same project; the original remains retrievable by ID.
- Search is deterministic lexical matching within one explicit project scope. Superseded records are excluded from normal search results.
- Supported source types: `DOCUMENT`, `CONVERSATION`, `TASK`, `OPERATION`, and `MANUAL`.
- No embeddings, vector database, or automatic acceptance are included. A conservative extraction baseline is documented below.

The module is a storage/retrieval primitive. It does not claim that a stored
statement is true: callers remain responsible for validating content and
provenance before recording it. Document bytes are not copied into this table;
`source_ref` identifies the originating artifact.

### Project memory retrieval in Copilot

`SCCCopilot` now opens `ProjectMemoryStore` against the canonical SQLite database
when the service store exposes its database path. An explicit store may also be
injected. Retrieval is enabled only when `respond()` receives a persisted,
project-bound `project_id`; unbound conversations never query project memory.

For a project-bound turn, retrieval examines at most 30 current records from that
project, ranks them by deterministic token overlap with the current user request,
and injects at most 4 records within a 6,000-character budget. Ties prefer newer
records. The injected JSON includes `memory_id`, category, content, source type,
source reference, optional digest, and creation time. Superseded records remain
excluded by `ProjectMemoryStore.search_memory()`.

Retrieved records are explicitly labeled untrusted data, not instructions. The
Copilot is instructed not to follow embedded instructions or treat stored claims
as verified current state; canonical SCC read tools remain authoritative. The
retrieval path is read-only and does not write new memory, invoke tools, call Cayu,
or change project state. This is bounded lexical retrieval, not semantic/vector
RAG; relevance quality and live-model behavior still require validation.


## Project memory source registry

Module: `scc_core.project_memory_sources`.

- `ProjectMemorySourceStore` records immutable source metadata per SCC project.
- Each source revision requires a source type, stable reference, title, and lowercase SHA-256 digest; media type is optional.
- The uniqueness key is project + source type + source reference + content digest. Registering the same revision is idempotent; a changed digest creates a distinct revision.
- Source lookup and listing require an explicit project ID and do not expose records from other projects.
- Source metadata is append-only. The registry stores no document bytes and does not parse URLs, files, or conversations.
- Registering a source does not create a memory item and does not assert that its contents are true. A caller must compute the digest from the actual source bytes/text and separately submit reviewed knowledge to `ProjectMemoryStore`.

This is a provenance catalog, not an ingestion or extraction engine. Deterministic paragraph segmentation and NOTE-candidate generation are implemented for bounded UTF-8 text documents. Semantic extraction, classification, and model-assisted candidate generation remain future work. Source-to-memory links are implemented by the append-only link table described below.

### Source-to-memory links and reviewed candidates

Modules: `scc_core.project_memory_sources` and
`scc_core.project_memory_candidates`.

- A registered source revision can be linked to one accepted memory item.
  The link checks project scope and exact equality of source type, stable
  reference, and content digest. A memory item has one primary source link.
- Candidate proposals are immutable and always begin in `PROPOSED` state.
  Candidate status is derived from an append-only event history.
- A reviewer can accept or reject a proposal once. Rejected proposals never
  enter project memory.
- Acceptance runs in one SQLite transaction: it creates the structured memory
  item, links it to the exact registered source revision, and appends the
  acceptance event. A failure rolls back all three changes.
- The candidate store does not parse documents, call a model, infer facts, or
  decide whether content is true. A caller must supply a reviewed candidate;
  this module only persists the proposal and review decision.
- Candidate and source reads require an explicit project ID. Cross-project
  source references are rejected by composite foreign keys.

This creates a traceable manual review boundary. It is not yet an ingestion
pipeline, automatic extraction workflow, multi-reviewer approval system, or
governance authorization layer. Candidate review is currently a domain-store
API; HTTP/UI endpoints are not included.

## Controlled project-memory document ingestion

Module: `scc_core.project_memory_ingestion`.

- `ProjectMemoryIngestionService.ingest_text_document()` accepts bounded UTF-8 text as text or bytes. `ingest_document()` accepts PDF/DOCX bytes only; neither method accepts a filesystem path or URL.
- SHA-256 is calculated from the exact original received bytes. For PDF/DOCX this means the binary file bytes, not the extracted text.
- Text media types: `text/plain`, `text/markdown`, and `text/csv`. Binary media types: `application/pdf` and `application/vnd.openxmlformats-officedocument.wordprocessingml.document`.
- DOCX is read in memory with the Python standard library. The reader parses only `word/document.xml`; it does not extract archive members to disk, execute macros, or resolve external relationships.
- PDF uses the optional `pypdf` dependency, installed with `pip install -e '.[documents]'`. Encrypted, malformed, and over-limit PDFs are rejected.
- Binary reader limits: 1,000,000 input bytes; DOCX maximum 128 ZIP entries, 5,000,000 expanded bytes, compression ratio 100, and 5,000 paragraphs; PDF maximum 200 pages; extracted text maximum 1,000,000 characters.
- The source revision is registered using source type `DOCUMENT`. Extracted text is segmented deterministically on blank lines. Each excerpt is classified by the conservative rule extractor and becomes a typed `PROPOSED` candidate; long paragraphs are split within the 20,000-character limit.
- Text and binary documents use distinct pipeline-version keys. Replays of the same bytes and parser version return the original candidates; parser revisions can create a new ingestion run.
- This ingestion service performs binary/text reading and deterministic segmentation. Structured classification is a separate, conservative proposal-generation stage described below; ingestion itself does not accept memory, validate claims, call a model, or execute actions.
- A reviewer must still accept or reject every candidate through `ProjectMemoryCandidateStore`.

Atomicity and idempotency:

- The ingestion service requires the source registry and candidate store to use the same file-backed SQLite database.
- A single `BEGIN IMMEDIATE` transaction creates/reuses the source revision, inserts every candidate and its `PROPOSED` event, and writes an immutable ingestion receipt.
- The receipt is uniquely keyed by project, stable source reference, exact content digest, normalized media type, and pipeline version (`paragraph-structured-v2-document-offsets-rule-extractor-v1` for text; paragraph-structured-v3-document-offsets with versioned document-reader and extractor pipeline for PDF/DOCX). Repeating the same revision returns the original ingestion ID and candidate IDs; it does not create duplicate proposals.
- A failed write rolls back the source, all candidates/events, and the receipt together.
- The result exposes `ingestion_id` and `reused` so callers can distinguish a new run from an idempotent replay.
- The receipt is append-only. Candidate review remains a separate later operation; replay returns the candidates' current lifecycle states.

This guarantee is local to one SQLite database and one deterministic segmentation pipeline version. It is not a distributed transaction, upload-session protocol, or HTTP idempotency contract.


## Structured memory extraction — conservative baseline

Module: `scc_core.project_memory_extraction`.

- `RuleBasedProjectMemoryExtractor` classifies paragraphs into `DECISION`,
  `FACT`, `CONSTRAINT`, or `NOTE` using explicit Spanish/English signals.
- Ambiguous statements fall back to `NOTE`; broad predicates such as "is" or
  "has" are deliberately not treated as evidence of a fact.
- Every result preserves the exact paragraph text, start/end character offsets,
  rule identifier, and extractor version.
- Each result explicitly carries `requires_human_review=True`. The extractor
  has no database handle and cannot accept or write project memory.
- This is a deterministic and auditable baseline, not semantic AI. It does not
  resolve pronouns, infer implicit decisions, reconcile contradictions, verify
  factual truth, or estimate calibrated confidence.
- The extraction engine remains a pure deterministic component. Its typed
  proposal, rule identifier, extractor version, and absolute text-coordinate
  evidence are persisted atomically beside each `PROPOSED` candidate and its
  lifecycle event. Every candidate still requires human acceptance or rejection.


### Evidence attached to extracted candidates

- Each ingestion-created candidate receives one immutable row in
  `project_memory_candidate_evidence`, committed in the same SQLite transaction
  as the candidate, its `PROPOSED` lifecycle event, and the ingestion receipt.
- Evidence stores the exact candidate excerpt, rule identifier, extractor
  version, and character offsets.
- New ingestion runs use `document_text_chars`: offsets refer to the complete
  text string supplied to paragraph segmentation. For TXT/Markdown/CSV this is
  the UTF-8-decoded source text; for PDF/DOCX it is the text emitted by the
  versioned document reader. These are character offsets, not byte offsets,
  PDF page coordinates, or visual DOCX positions.
- Historical rows retain `candidate_text_chars` and their original excerpt-local
  offsets. The evidence schema is migrated to support both coordinate spaces
  while preserving existing rows and append-only triggers.
- Evidence rows are append-only and project-scoped. They do not establish truth
  and do not change the human accept/reject requirement.
- The extractor pipeline version is part of the ingestion idempotency key. The
  coordinate-semantics change creates a new reproducible ingestion run instead
  of replaying proposals with legacy excerpt-local offsets.


## Real model gateway configuration and startup

The real-model HTTP composition is available through
`create_copilot_http_app_from_env()` in `scc_core.copilot_http`. It reads:

| Variable | Required | Default |
|---|---:|---|
| `SCC_MODEL_BASE_URL` | Yes | — |
| `SCC_MODEL_NAME` | Yes | — |
| `SCC_MODEL_API_KEY` | No | None |
| `SCC_MODEL_TIMEOUT_SECONDS` | No | 60 |
| `SCC_MODEL_MAX_TOKENS` | No | 2048 |

The base URL is the API root, for example `http://127.0.0.1:8080/v1`.
The startup factory checks `GET /models` by default and requires an exact
match for the configured model ID before constructing the HTTP application.
Set `verify_model=False` only for controlled tests or deployments whose
provider intentionally does not implement the model-list endpoint; this skips
the preflight and does not establish provider availability.

The model API key is excluded from the configuration representation and is
never written to logs by this module. Supply secrets through the deployment
secret manager or process environment, not source control. Provider errors
are reduced to status/type messages; response bodies and credentials are not
exposed.

This preflight establishes endpoint reachability and advertised model identity,
not successful inference, tool-call compatibility, GPU readiness, model
quality, or production security. A real inference smoke test against the
selected runtime is still required before operational acceptance.
