# SCC Project Memory and Copilot — Implementation & Contract

**Status:** source-inspected on SCC PR #7; implementation is branch-scoped, not merged to `main`. This document distinguishes executable behavior from target architecture.  
**Repository:** `YvanCastilloQuezada/SCC`  
**Branch:** `feat/copilot-http-integration-hardening`  
**PR:** [#7](https://github.com/YvanCastilloQuezada/SCC/pull/7)  
**Inspected head:** `c4df991d827d78c5c803f66865e2629d031c8f80`  
**Inspection date:** 2026-12-21

## 1. Executive determination

SCC PR #7 contains two separate persistence domains:

1. **Copilot conversation persistence** — principal-owned sessions and append-only user/assistant messages. It is conversational continuity, not canonical project knowledge.
2. **SCC project memory** — project-scoped, structured records with registered source revisions, extraction candidates, human acceptance, supersession and contradiction review/lineage. It is the institutional project record.

The Copilot can retrieve a small, lexical subset of accepted project-memory records when a session is bound to a project. Retrieval is read-only. The model is explicitly instructed to treat retrieved records as untrusted historical data, not instructions or verified current truth.

This is a useful foundation, not yet a complete transversal Copilot or universal Project Director. It does not autonomously ingest every project interaction, resolve project membership/ACLs, maintain a complete evolving project model, create plans, dispatch work, or accept deliverables.

## 2. Ownership and cross-system contract

| Concern | SCC | CAYU |
|---|---|---|
| Project identity, goals, constraints and official status | Canonical authority | Receives bounded execution context |
| Decisions, approvals, project permissions and acceptance | Canonical authority | Enforces runtime-local controls; cannot grant SCC authority |
| Institutional project memory and provenance | Canonical records and review lifecycle | Not authoritative for SCC project truth |
| Copilot sessions and user-facing conversation | SCC HTTP/session layer in this PR | CAYU sessions are execution sessions, not Copilot user sessions |
| Agent/task/session execution, workers, provider calls and recovery | Dispatches through governed adapter; records evidence | Native operational owner |
| Runtime knowledge, context, compaction, retrieval and session memory | May consume bounded evidence; does not duplicate runtime internals | Native operational capability |
| Artifacts and execution receipts | Independently verifies and decides acceptance | Produces/publishes operational artifacts |

**Invariant:** SCC project memory must not become a second CAYU operational memory/task/session engine. CAYU runtime memory must not become the canonical source for SCC project decisions. Exchange explicit, versioned references and evidence through public contracts.

### Version boundary

The SCC PR #7 tree does not vendor the CAYU runtime. CAYU 0.28.0 is the only supported operational engine and is integrated through the native Unix IPC contract maintained in the separate SCC-CAYU repository. SCC must not infer runtime behavior from copied or embedded implementation code; qualification must use the external contract and the actual CAYU process.

## 3. Copilot implementation

### Source map

| Path | Responsibility |
|---|---|
| `src/scc_core/copilot.py` | Model-neutral orchestration, tool allowlist, project memory retrieval and bounded prompt context |
| `src/scc_core/copilot_http.py` | Composition factory; binds service, model, principal resolver and persistent session service |
| `src/scc_core/copilot_memory.py` | SQLite session/message persistence and session service |
| `src/scc_core/model_gateway.py` | OpenAI Chat Completions-compatible HTTP adapter |
| `src/scc_core/identity.py` | `AuthenticatedPrincipal` verified-claims data contract; not an authenticator |
| `src/scc_core/api.py` | WSGI HTTP routes and request authentication boundary |
| `docs/SCC_COPILOT.md` | User-facing and implementation contract |
| `docs/SCC_HTTP_API.md` | Route and HTTP contract |
| `tests/test_scc_copilot.py` | Orchestration/tool behavior |
| `tests/test_scc_copilot_memory.py` | Persistence, isolation, append-only and idempotency behavior |
| `tests/test_scc_copilot_http.py` | Composition, bearer token, principal and HTTP integration tests |

### Behavior established by source inspection

- Model adapter contract is `CopilotModel.complete()`; normalized output is `ModelTurn`, not provider SDK objects.
- Model tools are an explicit allowlist of SCC reads: project/task/operation lists and Project Director objective/plan/task reads.
- Tool names, argument keys, types, ranges, call IDs, message sizes, tool-call counts, history and result payload sizes are bounded. Unknown tools fail closed.
- The model cannot call CAYU directly, invoke arbitrary Python, mutate project state, approve, dispatch or mark work complete.
- Project-bound sessions expose a narrower tool set; task/operation/objective reads are pinned to the persisted session project. Global project listing and cross-project plan lookups are not exposed in that scope.
- The persisted session project is authoritative for each turn; the request body cannot change it.
- The Copilot's project memory context is appended as untrusted historical data, with explicit instruction not to follow embedded instructions and to cite memory ID/source reference.
- Model response text is not proof that a mutation or execution occurred.

### Session persistence

Physical tables created by `CopilotMemoryStore` in the SCC SQLite database:

- `copilot_memory_meta`: schema version.
- `copilot_sessions`: session ID, principal ID, optional project ID, title, ACTIVE/ARCHIVED status and timestamps.
- `copilot_messages`: session ID, monotonic sequence, role (user/assistant only), content, optional idempotency key and timestamp.

Messages have append-only UPDATE/DELETE triggers. Session reads and writes are scoped by principal ID. Repeated append with the same idempotency key and identical role/content returns the existing message; conflicting reuse fails. Session archive is idempotent. History is bounded to the latest 20 messages.

The factory requires a file-backed database and ensures Copilot memory uses the same canonical SCC SQLite database as the service store. This avoids a second independent conversation database.

### Authentication and authorization limits

HTTP Copilot routes require both the existing SCC service bearer token and a trusted `principal_resolver`. The resolver must create `AuthenticatedPrincipal` only after credential verification. Client-supplied principal identity is rejected. Missing/untrusted principal or missing `copilot:use` fails closed.

However:
- `AuthenticatedPrincipal` is a claims contract, not an identity provider or credential verifier.
- The PR does not provide production identity-provider integration, account lifecycle, membership management, role administration, token rotation, or project ACL policy.
- Project binding is currently **data scoping**, not proof that the principal is authorized to access that project. A trusted project-membership/authorization check is still required before creating or using a project-bound session in production.
- The service bearer token is a shared service credential, not end-user identity.

Do not describe this as production multi-user authorization until the trusted resolver and project ACL enforcement are implemented and tested.

## 4. SCC institutional project memory

### Source map

| Path | Responsibility |
|---|---|
| `src/scc_core/project_memory.py` | Immutable accepted project-memory records and supersession |
| `src/scc_core/project_memory_sources.py` | Immutable source revision registry and memory-source links |
| `src/scc_core/project_memory_ingestion.py` | Bounded, idempotent document ingestion and receipt |
| `src/scc_core/project_memory_extraction.py` | Deterministic rule-based extraction |
| `src/scc_core/document_readers.py` | PDF/DOCX text extraction |
| `src/scc_core/project_memory_candidates.py` | Proposed candidates, evidence, append-only lifecycle and acceptance lineage |
| `src/scc_core/project_memory_duplicates.py` | Duplicate screening |
| `src/scc_core/project_memory_contradictions.py` | Narrow explicit-polarity contradiction signal |
| `src/scc_core/project_memory_contradiction_staging.py` | Detector-to-review staging |
| `src/scc_core/project_memory_contradiction_review.py` | Human review queue |
| `src/scc_core/project_memory_contradiction_evaluation.py` | Evaluation against labelled corpus |
| `src/scc_core/project_memory_contradiction_evidence.py` | Exact source/evidence descriptors |
| `src/scc_core/project_memory_contradiction_lineage.py` | Ingestion and acceptance lineage |
| `src/scc_core/project_memory_contradiction_dossier.py` | Review dossier projection |
| `docs/PROJECT_MEMORY_ACCEPTANCE_LINEAGE.md` | Acceptance and provenance contract |
| `docs/CONTRADICTION_CORPUS_ANNOTATION.md` | Human-labelled corpus protocol |
| `docs/CONTRADICTION_DOSSIER_PROVENANCE_RECONSTRUCTION.md` | Dossier provenance reconstruction |
| `tests/test_scc_project_memory*.py` | Focused module tests |

### Physical tables and lifecycle

The inspected modules create these tables in the **same SCC SQLite database** (not a separate memory database):

- Core accepted knowledge: `project_memory_meta`, `project_memory_items`.
- Source registry: `project_memory_sources`, `project_memory_source_links`.
- Candidate lifecycle: `project_memory_candidates`, `project_memory_candidate_evidence`, `project_memory_candidate_events`, `project_memory_candidate_acceptance_lineage`.
- Ingestion: `project_memory_ingestion_runs`.
- Contradiction review: `project_contradiction_review_cases`, `project_contradiction_review_events`.
- Contradiction evidence/lineage: `project_contradiction_case_evidence`, `project_contradiction_evidence_lineage`, `project_contradiction_memory_acceptance_lineage`.
- Additional dossier/evaluation modules maintain their own supporting records; inspect their source/migrations before treating this list as an exhaustive database inventory.

Key rules:
1. Accepted memory records, source revisions, source links, candidate evidence/events, acceptance lineage, ingestion receipts and contradiction review records are append-only or immutable under their table-specific triggers.
2. A source revision is identified by project, source type/reference and SHA-256 digest. New content digest creates a new revision.
3. Ingestion accepts bounded text/bytes and PDF/DOCX bytes; it does not accept a path or URL as document content. It hashes the exact supplied bytes, extracts deterministic paragraph candidates and records document-character offsets where available.
4. Ingestion creates **PROPOSED** candidates only. It does not create accepted project memory and does not invoke an LLM.
5. Candidate acceptance is a human-reviewed one-way transition. The memory item, source link, ACCEPTED event and acceptance-lineage record are written atomically. Failure rolls back the complete acceptance.
6. Supersession creates a new record linked to the previous record; the prior record is not edited/deleted.
7. Contradiction detection is deliberately narrow: explicit polarity conflicts over normalized identical propositions. It is not semantic contradiction detection. Ambiguous temporal/conditional/quoted cases abstain.
8. Staging is read-only against source memory/candidate lifecycle. It creates PENDING_REVIEW cases with evidence references. It does not infer human labels or auto-accept/reject memory.
9. Human review labels are CONFLICT, NO_CONFLICT or ABSTAIN; review records are append-only. Provenance metadata completeness does not authenticate the reviewer or prove source authenticity.

### Evidence chain

For document-derived accepted memory, the intended trace is:

`exact source bytes → SHA-256 source revision → ingestion receipt → extraction rule/version + source offsets → PROPOSED candidate → human acceptance event → immutable memory item + source link + acceptance lineage`

If later staged in a contradiction review:

`accepted memory/source revision → contradiction-side evidence → acceptance lineage link → PENDING_REVIEW → human label`

This establishes internal SCC traceability. It does not independently prove that the source is authentic or factually true, nor does it prove that the reviewer held external legal authority.

### Current retrieval inside Copilot

The current implementation in `SCCCopilot._project_memory_context()`:
- reads at most 30 accepted memory records from the bound project;
- tokenizes the user message and memory text with a simple case-folded lexical tokenizer;
- ranks by count of shared terms, then recency/IDs;
- selects at most 4 records and 6,000 serialized characters;
- includes memory ID, category, content, source type/reference/digest and creation time;
- does not retrieve PROPOSED candidates, source documents, ingestion receipts, contradiction cases, project plans or all historical conversation content.

Therefore it is **bounded lexical retrieval**, not semantic/vector retrieval, not a complete project-memory query engine, and not a proof that the retrieved item is current. The system prompt correctly requires canonical SCC tool verification before treating a record as current truth.

## 5. Contrast with CAYU memory and session contracts

CAYU runtime capabilities are not copied into SCC. Session persistence, task execution, workers and ArtifactStore remain responsibilities of the external CAYU 0.28.0 runtime; SCC governs authorization, project memory, verification and acceptance.

These are runtime concerns:
- CAYU session memory and transcript are tied to execution/session lifecycle.
- CAYU knowledge stores and recall support operational agent context and reviewed runtime knowledge.
- CAYU owns runtime state, task/workflow execution, usage and recovery.

SCC concerns are different:
- project charter, approved decisions, constraints, requirements, official status and institutional knowledge;
- human review and acceptance of project facts;
- provenance across project documents, decisions and deliverables;
- cross-session continuity that must survive replacing an execution runtime.

**Do not copy CAYU's knowledge/session tables into SCC or reimplement them in SCC.** SCC should pass a bounded, authorized project context to CAYU when dispatching and retain canonical project decisions/evidence itself. CAYU's operational memory can inform an agent's execution but cannot silently promote content into SCC accepted project memory.

The CAYU 0.28.0 IPC integration is defined by `docs/SCC_CAYU_ADAPTER_CONTRACT.md` and implemented in the separate SCC-CAYU repository. No vendored runtime is maintained in SCC.

## 6. Gaps against target architecture

| Capability | Current evidence | Remaining work |
|---|---|---|
| Principal-owned persistent Copilot sessions | SOURCE + focused tests present | Production trusted identity provider and lifecycle |
| Project-bound conversation scope | SOURCE + tests; persisted project ID | Project membership/ACL enforcement; do not equate scope with authorization |
| Read-only SCC tool access | SOURCE + focused tests | Broader domain read model only when needed |
| Accepted project memory | SOURCE + focused tests | Define project-wide capture policy and source classes |
| Document ingestion | SOURCE + focused tests | Governed ingestion API/connector, retention and access controls |
| Candidate review/acceptance | SOURCE + focused tests | Authenticated reviewer roles and operational review UX |
| Provenance/lineage | SOURCE + focused tests | External source authenticity and evidence retention |
| Contradiction detection | SOURCE + evaluation/review modules | Improve detector only with measured precision/recall and human-labelled corpus |
| Copilot memory retrieval | SOURCE; bounded lexical top-4 | Query-aware retrieval, ranking evaluation, freshness/supersession filtering and citations |
| Project Director | Separate project-director store/tools are read-only in Copilot | Persistent full lifecycle, planning, dependency/schedule/risk/change control and governed execution |
| Universal transversal Copilot | Partial HTTP/session foundation | Multiple project/domain workflows, durable task handoff, approvals and UI/CLI/MCP integration |
| SCC↔CAYU memory context exchange | Architectural ownership defined | Versioned context/evidence contract; no duplicate stores |
| Operational production | Not established by source/tests alone | Deployment hardening, ACL/security review, backups, retention, observability and live model validation |

## 7. Security and integrity risks to close

1. **Project ACL gap:** project ID binding prevents accidental cross-project tool queries but does not establish principal membership. Enforce authorization at session creation, listing, retrieval and every project-bound request.
2. **Copilot transcript vs project memory:** transcript is user/assistant dialogue; it is not automatically promoted to accepted project knowledge. Define explicit extraction/ingestion/review flow.
3. **Source reference vs source bytes:** registry stores metadata and digest, not source bytes. Ensure referenced artifacts remain access-controlled and recoverable.
4. **Reviewer identity:** reviewer strings in the contradiction corpus/queue are metadata unless bound to authenticated SCC principals and policy.
5. **Lexical retrieval limits:** shared words can retrieve irrelevant/outdated items; no confidence calibration or semantic relevance benchmark is established.
6. **Freshness and supersession:** `search_memory()` excludes records referenced by another item's `supersedes_memory_id`. This protects retrieval from superseded records at the store-query layer. Still add/confirm a Copilot-level regression test and handle cycles/branching or competing successors as explicit data-integrity concerns; do not infer that the chain resolves all temporal validity or contradictory facts.
7. **Prompt injection:** retrieved memory is untrusted data and marked as such; preserve this boundary for every future source and tool result.
8. **CAYU version drift:** do not import or embed CAYU implementation internals into SCC; use only the versioned native IPC contract.

## 8. Verification status

Source and focused test files were inspected on the PR #7 head listed above. This document does **not** claim that those tests were executed at this head. The PR description reports 64 SCC tests passed at the same head commit, but that run must be checked directly before relying on it; that CI does not prove production identity, project ACLs, live model inference, semantic retrieval quality, CAYU 0.28.0 host execution or end-to-end memory exchange.

## 9. Next investigation sequence

1. Add/verify Copilot-level regression tests proving superseded items are excluded from retrieved prompt context (the underlying store query already excludes them).
2. Map every project-memory table to its initializer/owner, schema version, migration behavior and backup/restore contract.
3. Trace API authorization for every Copilot and project-memory endpoint; close project ACL gap.
4. Determine which sources should enter project memory: uploaded docs, repository findings, task/operation receipts, decisions, conversations and external sources. Each needs explicit capture, provenance and review policy.
5. Define an SCC-owned project-context query interface for Copilot and Project Director; keep CAYU runtime memory native and separate.
6. Define versioned SCC→CAYU execution-context and CAYU→SCC evidence/learning receipt contracts. Never auto-promote runtime output to accepted memory.
7. Test the complete cycle from new process: project session → memory retrieval → source citation → proposed update → human acceptance → supersession → new session retrieval.
8. Validate CAYU 0.28.0 through the external IPC contract and actual SCC-CAYU runtime.

## 10. Evidence references

- `src/scc_core/copilot.py` — Copilot orchestration and lexical memory context.
- `src/scc_core/copilot_http.py` — canonical database composition and trusted principal resolver seam.
- `src/scc_core/copilot_memory.py` — `copilot_sessions` and `copilot_messages`.
- `src/scc_core/identity.py` — verified-claims contract only.
- `src/scc_core/project_memory.py` — immutable accepted records and supersession.
- `src/scc_core/project_memory_sources.py` — source registry and links.
- `src/scc_core/project_memory_ingestion.py` — ingestion receipts and deterministic extraction.
- `src/scc_core/project_memory_candidates.py` — candidate lifecycle and acceptance lineage.
- `src/scc_core/project_memory_contradictions.py` and `project_memory_contradiction_review.py` — narrow detector and human review.
- SCC does not include a vendored CAYU package; the runtime version is owned and reported by SCC-CAYU.
- `docs/SCC_COPILOT.md`, `docs/PROJECT_MEMORY_ACCEPTANCE_LINEAGE.md`, `docs/SCC_CAYU_ADAPTER_CONTRACT.md`, `docs/SCC_CAYU_INTEGRATION_RUNBOOK.md`.


## 11. Project ACL and Project Director read integration (PR continuation)

**Current implementation branch head when last inspected:** `f2366d9cf25d17f2ed83404340a8609824c1429e` (subsequent documentation updates may advance this branch head).

The branch now adds `src/scc_core/project_access.py`, a project-scoped ACL store that shares the canonical SCC SQLite database. It stores explicit OWNER, ADMIN, EDITOR and VIEWER grants, uses a partial unique index for one active grant per principal/project, records append-only grant/revocation events and denies access when no active grant satisfies the requested role.

The SCC HTTP API wraps the original route surface rather than replacing the existing project/task/plan handlers. Project-scoped Copilot sessions require an active grant when created, listed by project, and on every turn. Project Director objective/plan reads and project task/plan mutations resolve their project ID from the canonical objective/plan record before checking ACL; a caller-supplied objective or plan ID is not treated as proof of project membership. Project-bound Copilot tools now include read-only objective, plan-revision and plan-task operations; the Copilot verifies that objective/plan identifiers resolve to the fixed project ID before executing them.

Added focused tests:
- `tests/test_project_access.py`: explicit deny-by-default, grant idempotency, role hierarchy, revocation and project isolation.
- `tests/test_scc_api_acl.py`: project-bound session denial, ACL re-check on each turn, project objective reads, plan details and unscoped collection denial.

The branch workflow includes a separate Copilot/project-ACL test step. At the time this note was written, GitHub had not returned a workflow run or status check for the updated head. These tests are therefore **authored, not verified as executed**.

### Important remaining ACL lifecycle limitations

1. The existing legacy project-creation route still creates a project without atomically bootstrapping an OWNER grant. The ACL store does not yet provide a public membership-management endpoint or a trusted administrator policy for grant/revocation. Do not expose `grant_access` directly to user input.
2. Existing projects will have no ACL grants until a governed migration/provisioning process assigns owners and members. Do not auto-grant every existing project to the first caller.
3. The service bearer token remains a service boundary. Production must supply a trusted principal resolver and authorization claims; caller-provided IDs are not identity.
4. The new ACL protects the Copilot/project-scoped routes implemented here, but does not claim a complete authorization review of every SCC HTTP route, memory-source route, future endpoint or deployment boundary.
5. The session route currently obtains the persisted session scope through the session memory object; a public session lookup method would reduce coupling before production hardening.

### Next technical order

1. Complete a trusted, atomic project bootstrap flow that creates the project and first OWNER grant in one SQLite transaction; define the exact authority/permission claim for project creation.
2. Add governed ACL grant/revoke endpoints or service operations restricted to project OWNER/ADMIN and append-only audit events.
3. Migrate existing projects through an explicit ownership mapping; retain unmapped projects as inaccessible instead of guessing owners.
4. Restore/confirm project-scoped task creation and operation reads/writes, including project ID derivation for plan publish and dispatch.
5. Execute the newly added unit/API/Copilot tests on this head; resolve failures before calling ACL implementation complete.
6. Map Project Context Snapshot v1 to the current governed-dispatch request contract and SCC↔CAYU 0.28.0 adapter. No Snapshot v1 runtime delivery is claimed by this ACL work.
7. Implement the snapshot builder, CAYU validation/receipt persistence and SCC acceptance only after that mapping is completed; keep project memory and CAYU execution memory separate.

## 12. Snapshot and ACL implementation update — 2026-12-22

This section supersedes any earlier note that the ACL/Snapshot tests were only authored and not executed.

The SCC branch now has Project Context Snapshot v1 construction from immutable approved Project Director baselines, published plans/tasks, and accepted memory with source/acceptance lineage. The snapshot is digest-bound and included in the existing governed-dispatch payload. The SCC evidence verifier checks the snapshot identity and digest in the CAYU result and receipt.

The project baseline approval reference is distinct from the CAYU execution preauthorization reference. SCC does not accept a caller-provided authorization reference. A trusted server-side `execution_authorization_ref_resolver` must issue/verify the reference in CAYU's `ExecutionGovernanceStore`; if not configured, dispatch fails closed. A unit contract test covers missing, invalid and valid resolver outputs. The concrete resolver adapter for the deployed CAYU 0.28.0 runtime remains pending, so no production Snapshot dispatch is claimed.

The earlier green CI run validated the preauthorization-free Snapshot builder and existing native CAYU IPC/authority suites. The later refactor separating baseline approval from execution preauthorization and adding the resolver contract must pass CI on the current head before being called verified.


## 13. CAYU authorization ownership correction — 2026-12-22

The SCC `ExecutionGovernanceStore` is an SCC-owned authorization and dispatch-intent store, not a CAYU component. CAYU 0.28.0's `ToolCallPreauthorizationStore` is a separate native control for one exact tool call, scoped to task/tool/arguments and single use. It must not be represented as the approval source for the complete SCC operation.

The API resolver is therefore an SCC-side lookup of an already-issued authorization reference. The actual CAYU boundary remains the existing native task-creation IPC contract. Snapshot identity/digest echo from the deployed CAYU worker remains to be demonstrated by E2E.


## 14. Snapshot-bound SCC authorization lookup — 2026-12-22

The API constructs the authorization digest context from the Snapshot identity, baseline approval reference and accepted memory context items. The default resolver performs a read-only exact lookup in SCC's existing `ExecutionGovernanceStore`; it does not issue ALLOW decisions. Multiple matches are treated as a conflict and fail closed. The opportunity policy accepts only the required fields and the enumerated Snapshot metadata fields.
