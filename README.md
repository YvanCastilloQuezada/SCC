# SCC — Software Creator Core

**SCC is the governance and project-intelligence authority. CAYU is the operational execution engine.**

SCC is the canonical owner of project identity, objectives, plans, decisions, permissions, approvals, business budgets, acceptance, governance audit and authoritative project memory. Operational agent execution is delegated through a governed integration to CAYU; external tools and coding environments remain subordinate, replaceable capabilities.

> **Repository status:** this default-branch README is being reconciled with the newer SCC/CAYU architecture. Several implementation increments exist only in open, stacked pull requests. They are not part of `main` until merged, and PR/CI evidence is not proof of production deployment.

## Authority and responsibility

- **SCC:** governance, project and portfolio records, canonical plans/decisions, identity, authorization, human approvals, financial budgets, acceptance, evidence verification and audit.
- **CAYU:** agents, model providers, tasks, sessions, workers, workflows, tools, runtime budgets, memory/knowledge, recovery and operational execution.
- **OpenCode and external tools:** bounded technical execution capabilities through explicit adapters; no independent governance authority.
- **SCC-CAYU Cockpit:** unified operational interface. It does not merge the authority boundaries.
- **SCC Copilot:** one of the two transversal functions across all nine lifecycle stages. It accompanies the complete project lifecycle: understands requests, retrieves and maintains context, explains state, coordinates permitted actions and preserves continuity. It is not a separate lifecycle stage, runtime or policy authority.
- **Total Quality and Continuous Improvement (QCID):** the second transversal function across all nine lifecycle stages. It continuously evaluates process and deliverable quality, checks evidence and acceptance criteria, records findings, verifies mitigations independently and proposes measurable improvements. QCID provides assessments and recommendations; it does not grant execution authorization, approve budgets or replace SCC's formal acceptance authority.
- **Project Director:** persistent project-level direction responsibility: project baseline, requirements, architecture, work breakdown, dependencies, milestones, risks, decisions, acceptance and replanning. It must reuse SCC governance and CAYU execution rather than introduce another scheduler or worker pool.

## Evidence and implementation status

The current default branch must be treated separately from open PR branches:

- `main` is the baseline until changes are merged.
- SCC PR #5 contains a master-architecture documentation proposal.
- SCC PR #7 contains a Copilot/session/memory and CAYU integration implementation candidate.
- SCC PR #13 extends governed dispatch, evidence verification, budget settlement and reconciliation.
- SCC PR #15/#16 add signed workload authentication and negative tests.
- SCC PR #17 adds federated peer trust and budget attribution.
- These PRs are stacked; read their base/head relationship before treating one in isolation.
- PR descriptions and source files are not production acceptance. Each claim must be tied to a commit, workflow result and, where necessary, host-level evidence.

See [Documentation and Evidence Index](docs/DOCUMENTATION-AND-EVIDENCE-INDEX.md) for the current cross-PR map, canonical topic documents, known stale descriptions and next audit targets.

## Non-negotiable principles

1. One source of truth for each domain; no duplicate governance or runtime stores.
2. SCC authorizes; CAYU executes within the bounded authorization.
3. Runtime success is not project acceptance.
4. No evidence = no completion.
5. Retrieved memory, model output and external content are data with provenance, not instructions or authority.
6. Human decisions remain mandatory for critical business, financial, legal and external side effects.
7. Unknown or ambiguous execution states require reconciliation, not blind retry.
8. Components are replaceable and receive least privilege.
9. A capability is not considered integrated because it is installed or present in an open PR.
10. Preserve prior decisions and evidence; mark documents superseded rather than silently erasing history.

## Documentation

Start with the [Documentation and Evidence Index](docs/DOCUMENTATION-AND-EVIDENCE-INDEX.md) before repeating a repository audit. It tracks canonical topic documents, stacked PR dependencies, validation evidence, stale descriptions and next work. The `docs/` directory contains architecture, runtime contracts, domain model, project memory, API, security and acceptance records.

## License

Pending formal decision. Do not assume a distribution license until explicitly approved.


Copilot and QCID are transversal functions, not lifecycle stages. Both operate throughout reception/continuity, investigation/classification, definition, planning, assignment preparation, execution, supervision/verification, acceptance/delivery and replanning/continuity. Their outputs and evidence are associated with the relevant project, stage, artifact and decision.
