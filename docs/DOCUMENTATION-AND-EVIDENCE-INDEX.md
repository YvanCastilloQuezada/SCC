# SCC documentation and evidence index

**Cut-off:** 2026-12-21  
**Baseline:** SCC `main`; active work is distributed across open pull requests.  
**Purpose:** preserve audit findings and prevent repeated repository-wide searches. This is a status snapshot, not a declaration that open PRs are merged or deployed.

## 1. Read-before-search protocol

Before repeating an investigation:
1. Confirm the target repository, branch and commit.
2. Read this index and the topic's canonical document.
3. Check whether the relevant PR or branch has changed since the recorded snapshot.
4. Re-open source only when its commit/blob SHA changed, a status claim needs verification, or an explicit acceptance test remains unanswered.
5. Update this index and the owning topic document after each material finding.

Evidence states:
- **MAIN:** inspected on SCC default branch.
- **PR:** inspected on an open PR branch; not in main.
- **CI:** workflow/job result retrieved for a specific run and commit.
- **SOURCE:** source inspected, not executed.
- **PENDING:** evidence missing or test not executed.
- **STALE:** older version/branch snapshot that must not be treated as current.

## 2. Active pull-request graph

These branches are stacked. A downstream PR targets the preceding branch, not necessarily main. Do not merge or cherry-pick them independently without checking the dependency chain.

| PR | Head branch | Base branch | State | Main content |
|---|---|---|---|---|
| [#5](https://github.com/YvanCastilloQuezada/SCC/pull/5) | architecture documentation branch | main | Open, mergeable | Master architecture, runtime adapter contract, domain data model, acceptance scenarios; older CAYU 0.27.0 selection snapshot. |
| [#7](https://github.com/YvanCastilloQuezada/SCC/pull/7) | `feat/copilot-http-integration-hardening` | `feat/f1-scc-core-foundation` | Open, mergeable | SCC Copilot HTTP/session/memory, CAYU IPC/evidence integration, opportunity policy, model registry, project-memory ingestion/lineage/contradiction pipeline. |
| [#13](https://github.com/YvanCastilloQuezada/SCC/pull/13) | `integration/scc-cayu-governance-read-api-20261219` | PR #7 head | Open, mergeable | Authorization/read APIs, fenced dispatch-intent lifecycle, artifact evidence verification, budget settlement and reconciliation worker. |
| [#15](https://github.com/YvanCastilloQuezada/SCC/pull/15) | `fix/scc-authenticated-workload-verifier-20261220` | PR #13 head | Open, mergeable | Short-lived HMAC-signed workload credentials, issuer/subject/motor/permission binding and one-time jti consumption. |
| [#16](https://github.com/YvanCastilloQuezada/SCC/pull/16) | authentication test branch | PR #15 head | Open, mergeable | Negative route tests for missing signed workload token. PR description says tests not executed. |
| [#17](https://github.com/YvanCastilloQuezada/SCC/pull/17) | `feat/scc-federated-trust-and-usage-attribution-20261220` | PR #15 head | Open, mergeable | Federated peer trust registry, workload credential fingerprint binding and budget attribution projection. PR description says new tests not executed. |
| [#9](https://github.com/YvanCastilloQuezada/SCC/pull/9) | OPC governance branch | separate base | Open, mergeable | Single-owner OPC registry, agent identities/mandates, scoped grants and approval policies; trusted authentication remains a limitation. |
| [#14](https://github.com/YvanCastilloQuezada/SCC/pull/14) | governed dispatch branch | separate base | Open, not mergeable | Dispatch API and threading fix; reconcile overlap with PR #13 before further work. |

Other PRs discovered: #1, #3, #4, #6, #8, #10 and #12. PR #10 and #8 are closed. Their full implementation/status has not been inventoried in this index.

## 3. Canonical topic documents

| Topic | Canonical path | Current evidence / limitation |
|---|---|---|
| Master architecture | `docs/SCC_MASTER_ARCHITECTURE.md` | PR #7 ancestry; target architecture, not proof of every module. |
| Runtime adapter contract | `docs/SCC_RUNTIME_ADAPTER_CONTRACT.md` | PR #7 ancestry; older CAYU 0.27.0/HTTP adapter snapshot. |
| Domain data model | `docs/SCC_DOMAIN_DATA_MODEL.md` | Logical model; not a physical schema or migration. |
| Acceptance scenarios | `docs/SCC_ACCEPTANCE_SCENARIOS.md` | Target scenarios; map each to actual tests and runtime evidence. |
| Copilot | `docs/SCC_COPILOT.md` | PR #7; session/API/memory implementation must be read alongside current source and tests. |
| HTTP API | `docs/SCC_HTTP_API.md` | PR #7 and later PR #13/#15 extensions; main does not contain all stacked changes. |
| Project memory | `docs/PROJECT_MEMORY_ACCEPTANCE_LINEAGE.md` | PR #7; source provenance, lineage and contradiction handling. |
| CAYU integration | `docs/SCC_CAYU_INTEGRATION_RUNBOOK.md`, `docs/SCC_CAYU_ADAPTER_CONTRACT.md` | PR #7; reconcile HTTP/0.27 and IPC/0.28 paths. |
| Compatibility matrix | `docs/SCC_CAYU_COMPATIBILITY_MATRIX.md` | Older 0.27.0 snapshot; not current runtime acceptance. |
| Federated trust | `docs/FEDERATED_TRUST_AND_RUFLO_ADOPTION.md` | PR #17; tests pending per PR description. |
| Reconciliation worker | `docs/SCC_OPPORTUNITY_RECONCILIATION_WORKER.md` | PR #13; inspect claim/lease/recovery and operational supervisor. |

## 4. Findings already established

### Copilot and project memory (PR #7)
- Principal-scoped Copilot session creation, listing, turn handling and archival are described and included in PR #7's changed-file inventory.
- The PR contains `copilot.py`, `copilot_http.py`, `copilot_memory.py` and focused tests.
- Project memory has explicit sources, ingestion, candidates, duplicates, contradiction dossier/evaluation/review/staging and lineage modules.
- This is not proof of a fully deployed conversational interface or a universal Project Director.
- Retrieved/model-generated content requires provenance and review; it must not silently become authoritative project truth.

### CAYU execution and evidence (PR #7 ancestry)
- SCC has a CAYU IPC transport, evidence verifier, opportunity policy and dual-GPU demo in the PR branch.
- PR #7 describes RTX 3060 and RTX A400 as separate inference servers, not combined VRAM.
- CAYU completion is not SCC acceptance; SCC independently verifies dossier, artifact bytes, usage and authorization.
- Live host inference, throughput, real token metering and process-kill recovery are not established by CI.

### Governed dispatch and reconciliation (PR #13)
- Authorization and dispatch-intent projections, scoped dispatch, claims/fencing, runtime submission receipts and reconciliation are in the PR #13 changed-file inventory.
- The PR describes atomic terminal intent + budget settlement + governance/budget events.
- New authentication/motor-binding tests were explicitly pending in the PR description at its latest recorded update.
- The optional reconciliation poller is separate from dispatch and must not become a second task engine.

### Workload authentication (PR #15/#16)
- HMAC-SHA256 signed workload tokens are resolved server-side; claims do not grant arbitrary permissions or select another motor.
- Audience, issuance/expiry, maximum token lifetime and one-time jti consumption are described.
- PR #16 adds negative route tests for missing signed tokens.
- Test execution for the latest changes remains pending according to the PR descriptions.

### Federation and attribution (PR #17)
- Peer registry is append-only with issuer/subject, key ID and credential fingerprint binding.
- Endpoint policy is HTTPS-only except loopback development; project/capability allowlists are explicit.
- Budget attribution groups by project/principal/motor/reservation state.
- Provider/model-level attribution is unavailable until trusted receipts carry those identifiers; do not infer it.
- PR description says new tests have not yet been executed.

## 5. Stale and conflicting documentation

1. **SCC main README before this branch:** describes SCC as an autonomous platform owning its own execution runtime, agent factory, model gateway, planning engine, code factory, browser and desktop agents. This conflicts with the later decision to use CAYU as the single operational runtime. The correction in this branch explicitly preserves the distinction between main and open PRs.
2. **PR #5 architecture and runtime adapter contract:** records CAYU 0.27.0 and generic HTTP routes. Treat as historical/earlier design until reconciled with the CAYU 0.28.0 IPC path in SCC-CAYU PR #1 and SCC PR #7.
3. **PR #7 vendored CAYU source:** its changed-file inventory includes `vendor/cayu/0.27.0`, while its summary describes CAYU 0.28.0 integration. This is a material version mismatch; inspect actual imports, lockfile, runtime package and server before asserting 0.28 compatibility.
4. **SCC-CAYU PR #1:** has a native CAYU 0.28.0 Unix IPC opportunity workflow, while SCC PR #7 includes an IPC integration and vendored 0.27.0 source. The two paths must be compared by protocol, task contract, evidence format, auth and exact runtime version; do not assume they are interchangeable.
5. **PR #13 and descendants:** latest API/security changes supersede earlier statements in PR #7, but only in the stacked branch chain. Main remains older until merges.
6. **Validation prose:** PR #7's earlier passing test count does not cover tests added later in PR #13/#15/#16/#17. Track CI by exact tested commit, not by PR lineage alone.

## 6. Cross-repository authority contract

- SCC owns canonical project/business identity, plans, approvals, budgets, decisions, acceptance and governance audit.
- CAYU owns runtime agents, sessions, tasks, workers, model providers, tools, operational memory/knowledge, execution and recovery.
- SCC stores references to CAYU execution evidence; it must not duplicate CAYU's task/session database.
- SCC project memory and CAYU runtime memory/knowledge are different domains. Provenance, access scope and review state must be retained.
- OpenCode and federated peers are bounded execution/integration capabilities, not additional governance or runtime authorities.
- The SCC-CAYU Cockpit is an interface, not a new authority layer.

## 7. Next work — continue from here

1. Reconcile CAYU version across SCC PR #7 vendored source, dependency lock, app composition and SCC-CAYU PR #1.
2. Inspect Copilot HTTP routes and session service in PR #7 against its tests, principal resolver and memory contract.
3. Inspect project-memory ingestion, source registry, acceptance lineage, contradiction evaluation and supersession rules; identify canonical persistence tables and migrations.
4. Inspect PR #13's four dispatch lifecycle mutation routes, fencing/lease expiry, stale claim handling, runtime submission receipt and atomic budget settlement.
5. Inspect PR #15 token verification, secret rotation, jti consumption, issuer/subject/motor binding and revocation behavior.
6. Inspect PR #17 federation registry and cross-project/capability authorization, plus what evidence is missing for remote peer authentication.
7. Compare SCC PR #9 OPC owner/agent registry against SCC-CAYU PR #1 agent catalog/AgentDirector. Prevent duplicate identities, mandates or approval stores.
8. Map every claim in `SCC_ACCEPTANCE_SCENARIOS.md` to a real test, CI run, local-host run or explicit PENDING status.
9. Correct old 0.27.0 HTTP docs only after deciding whether they are retained as an alternative adapter or formally superseded by 0.28.0.
10. Keep all PR relationships and merge dependencies explicit; do not merge stacked PRs out of order.

## 8. Update protocol

For each material audit:
- record repository, branch, commit, PR and date;
- retain exact paths and blob SHAs for critical source/doc files;
- distinguish code inspection from executed tests and host validation;
- update the canonical topic document and this index;
- mark superseded content with a replacement link rather than deleting history;
- do not infer completion from PR descriptions or test-file existence;
- preserve local-only work, backups and branches until their contents and dependencies are understood.


## 9. Two transversal functions across all nine lifecycle stages

The lifecycle architecture has two transversal functions. They operate throughout all nine stages; neither is a stage or a phase-specific module.

### 9.1 SCC Copilot — transversal coordination and continuity

Copilot accompanies the lifecycle end to end. It understands and clarifies requests, retrieves project context and memory, explains authoritative project state, coordinates permitted SCC services and CAYU execution paths, communicates progress and blockers, and preserves continuity through handoffs and replanning.

Copilot does not become a second runtime, grant its own permissions, approve business decisions, or bypass SCC governance. It invokes only capabilities allowed by the authenticated principal, project scope and current policy.

### 9.2 Total Quality and Continuous Improvement (QCID) — transversal quality governance

QCID operates throughout the lifecycle by evaluating process and deliverable quality against explicit criteria; checking evidence provenance and artifact digests; recording findings and severity; requiring independent verification of assessments and mitigations; identifying recurring causes; and proposing measurable improvement actions.

QCID emits quality evidence, findings and recommendations. It does not authorize dispatch, change policy, approve budgets, deploy changes or accept business deliverables. Those authorities remain with SCC and the designated human/governance decision-makers.

### 9.3 Coverage matrix

| Lifecycle stage | Copilot contribution | QCID contribution |
|---|---|---|
| 1. Reception and continuity | Understand request, recover context, identify project and preserve handoff | Check request completeness, traceability and initial quality risks |
| 2. Investigation and classification | Retrieve sources, explain findings and coordinate classification | Evaluate source quality, provenance, contradictions and confidence |
| 3. Definition | Clarify objectives, constraints and expected outcomes | Review requirement clarity, testability, consistency and acceptance criteria |
| 4. Planning | Coordinate Project Director, planning and agent selection | Review plan coherence, dependencies, risk controls and measurable quality gates |
| 5. Assignment preparation | Explain assignment, prompts, boundaries and authorized scope | Check task definition, evidence expectations, quality criteria and readiness |
| 6. Execution | Maintain context, coordinate permitted agents/tools and report progress | Monitor quality signals, evidence completeness, deviations and findings |
| 7. Supervision and verification | Explain execution state, coordinate review and resolve information gaps | Verify artifacts/evidence, assess findings and independently validate mitigations |
| 8. Acceptance and delivery | Assemble traceable status and communicate decision inputs | Provide quality assessment and verified evidence; SCC retains acceptance authority |
| 9. Replanning and continuity | Carry forward decisions, memory, unresolved work and next authorized steps | Feed lessons learned and measurable improvement proposals into the next cycle |

### 9.4 Architectural placement

- Copilot is an SCC transversal coordination capability exposed through the Cockpit/API/conversational interfaces. It uses SCC project context and calls governed services; it does not own a separate task engine.
- QCID is an SCC transversal quality-governance capability. Its append-only assessments, findings, verification and improvement proposals are bound to project, lifecycle stage, artifact reference and evidence digest.
- Project Director, Memory Manager, Agent Selector and Prompt Director are existing lifecycle capabilities coordinated within the SCC architecture. Do not recreate them as parallel systems.
- CAYU remains the operational execution engine. It supplies execution results and artifacts; QCID assesses quality and SCC decides governance/acceptance.
- Every lifecycle stage must be able to reference Copilot context/coordination and QCID evidence where applicable. A stage cannot be marked complete merely because an agent or runtime reports success.

### 9.5 Documentation maintenance rule

Preserve these two transversal functions in the system-context diagram, lifecycle diagram, responsibility matrix and acceptance/evidence index. If a diagram or table depicts them as single-stage components, the architecture representation is incomplete.
