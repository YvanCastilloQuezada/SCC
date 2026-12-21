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

The SCC PR #7 tree vendors **CAYU 0.27.0**, proven by:
- `vendor/cayu/0.27.0/pyproject.toml` declaring `version = "0.27.0"`;
- `vendor/cayu/0.27.0/README.md` describing its native session, context/memory and reviewed-knowledge capabilities;
- source under `vendor/cayu/0.27.0/src/cayu/`.

The SCC PR #7 description also refers to a CAYU 0.28.0 Unix IPC integration, and `docs/SCC_CAYU_ADAPTER_CONTRACT.md` / `docs/SCC_CAYU_INTEGRATION_RUNBOOK.md` point to the separate SCC-CAYU repository's 0.28.0 implementation. Therefore, the vendored 0.27.0 source is not evidence of 0.28.0 behavior. The old `integration/cayu/` application is explicitly marked legacy by the runbook. The 0.28.0 integration must be qualified against the external SCC-CAYU IPC contract and actual runtime, not by importing or assuming the vendored implementation.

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

The PR #7 vendor snapshot is CAYU **0.27.0**. Its upstream README describes native durable execution sessions, transcripts/events/checkpoints/recovery, context projection/compaction/overflow handling, reviewed knowledge, keyword/vector retrieval and long-term recall. Its source is under `vendor/cayu/0.27.0/src/cayu/sessions/`, `.../memory/`, `.../knowledge/` and `.../storage/`.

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

The 0.28.0 IPC integration is a separate contract in `docs/SCC_CAYU_ADAPTER_CONTRACT.md` and the SCC-CAYU repository. The vendored 0.27.0 source is a comparison/reference snapshot only, not a 0.28.0 runtime dependency proof.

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
8. **CAYU version drift:** do not import internal APIs from vendored 0.27.0 as if they were 0.28.0 public contracts.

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
8. Validate CAYU 0.28.0 through the external IPC contract and actual SCC-CAYU runtime, not the 0.27.0 vendor snapshot.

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
- `vendor/cayu/0.27.0/pyproject.toml` — explicit vendored version.
- `docs/SCC_COPILOT.md`, `docs/PROJECT_MEMORY_ACCEPTANCE_LINEAGE.md`, `docs/SCC_CAYU_ADAPTER_CONTRACT.md`, `docs/SCC_CAYU_INTEGRATION_RUNBOOK.md`.
