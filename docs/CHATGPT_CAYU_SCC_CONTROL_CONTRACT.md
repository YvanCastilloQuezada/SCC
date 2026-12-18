# ChatGPT–CAYU–SCC Control Contract

## Status

Architecture contract proposal for the OPC Foundation. This document does not claim that a ChatGPT-to-local-CAYU transport, CAYU adapter, or authenticated SCC dispatch API already exists. Those components must be implemented and tested in their owning repositories.

## 1. Authority model

- The human owner is the only company owner and retains reserved legal and strategic decisions.
- ChatGPT is the strategic intake and planning interface to the owner. It clarifies the owner's objective, defines the expected outcome and constraints, and submits an initial project brief to the Project Manager agent. ChatGPT does not dispatch each specialist task or supervise routine task execution.
- CAYU is the sole operational execution runtime. It owns agent runtime lifecycle, worker scheduling, capability matching, assignment, queues, retries, execution state, tool invocation, and operational telemetry.
- SCC is the governance authority and system of record for company objectives, organizational positions, agent identity, mandates, delegations, permissions, approvals, budgets, work orders, verification and audit.
- Agents are operational identities. They do not acquire company ownership, legal representation, bank authority or owner identity.

ChatGPT must not connect to individual agent runtimes or bypass CAYU. CAYU must not create its own governance permissions or treat a task submitted by ChatGPT as authorization.

## 2. Responsibility matrix

| Capability | ChatGPT planner | CAYU runtime | SCC governance |
|---|---|---|---|
| Interpret owner intent | Responsible | — | Records approved objectives |
| Define objective brief, desired outcome and owner constraints | Responsible | — | Records approved objective |\n| Decompose project into specialist work packages | Provides initial brief and reviews plan | Hosts execution | Project Manager agent is governed by SCC position/mandate |\n| Direct specialist agents and coordinate dependencies | Reviews consolidated plan/results | Project Manager agent delegates through native CAYU mechanisms | Mandates and work orders constrain each task |
| Maintain agent runtime and availability | — | Responsible | Stores governed identity and assignment |
| Match task to agent capabilities | May request capabilities | Responsible | Mandate and assignment constraints |
| Queue, schedule, retry and execute | — | Responsible | No duplicate scheduler/runtime |
| Decide whether action is permitted | No | Enforces gate result | Authoritative policy decision |
| Reserve budget and consume approval | No | Calls dispatch protocol | Authoritative transactional control |
| Produce execution evidence | Reviews | Collects and returns | Stores references and verification |
| Accept material deliverable | Recommends | Cannot self-accept | Independent verification / owner for reserved matters |
| Escalate reserved decisions | Raises request | Pauses affected work | Routes to human owner |

## 3. End-to-end work lifecycle

1. Owner communicates an objective to ChatGPT.
2. ChatGPT resolves the objective, scope, deliverables, priority, due date, dependencies, risk class and acceptance criteria. Missing critical information is returned as a clarification request rather than guessed.
3. ChatGPT submits a work package to the trusted CAYU ingress adapter.
4. CAYU validates the caller, schema, idempotency key and referenced SCC work order. Invalid or duplicate requests are rejected or return the original receipt.
5. CAYU selects an eligible agent using required capabilities, active runtime status, availability, workload, model/tool compatibility and SCC assignment/mandate constraints.
6. Before any consequential side effect, CAYU calls the SCC dispatch authorization boundary with the exact operation ID, payload digest, agent, work order, permission, resource, decision type and budget reference.
7. SCC re-evaluates current assignment, mandate, delegation, permission, approval, policy revision, budget period/currency/capacity and segregation-of-duties constraints. It atomically reserves budget capacity and consumes any required one-time approval before allowing dispatch.
8. CAYU executes the operation and records an immutable dispatch receipt. A stale pre-authorization is never sufficient.
9. CAYU emits progress, blocked, retry, completion and failure events. Events are authenticated, ordered or versioned, idempotent and correlated to the same task/work-order/operation IDs.
10. CAYU returns deliverables and evidence metadata. A task marked complete by CAYU is not automatically accepted by SCC.
11. SCC moves the work order to verification. A verifier distinct from the executor evaluates the acceptance criteria and evidence. Reserved, high-risk or regulated matters are escalated to the owner or qualified professional.
12. ChatGPT reviews the verified result against the original objective and may submit a follow-up work package. It cannot change SCC authorization or mark its own work as independently verified.

## 4. External work package envelope

The ChatGPT-to-CAYU adapter should accept a versioned envelope equivalent to:

```json
{
  "contract_version": "1.0",
  "request_id": "uuid",
  "idempotency_key": "stable-key",
  "source": {
    "type": "chatgpt_planner",
    "conversation_ref": "opaque-reference"
  },
  "work": {
    "work_order_id": "scc-work-order-id",
    "objective_id": "scc-objective-id",
    "title": "Prepare a market analysis",
    "description": "Analyze the defined target market and produce an evidence-backed report.",
    "required_capabilities": ["market_research", "business_analysis"],
    "preferred_position_codes": ["MARKETING"],
    "priority": "NORMAL",
    "due_at": null,
    "dependencies": [],
    "acceptance_criteria": [
      "Define target segments and cite source evidence",
      "State assumptions and limitations",
      "Provide a decision-ready recommendation"
    ],
    "constraints": [
      "Do not contact customers or suppliers",
      "Do not publish content or incur expenditure"
    ],
    "risk_class": "LOW"
  },
  "governance": {
    "scc_work_order_ref": "opaque-reference",
    "authorization_mode": "evaluate_at_dispatch",
    "budget_ref": null
  },
  "callback": {
    "event_contract": "cayu-task-events-v1"
  }
}
```

This is a conceptual envelope, not an existing CAYU API payload. Field names must be mapped to the exact public CAYU task schema after inspecting the target CAYU version. Do not invent a second CAYU task model if its native task schema already represents the required fields.

## 5. CAYU response and event contract

CAYU should return an acceptance receipt with:
- request_id and task_id;
- accepted/rejected status and rejection reason;
- selected agent identity and governed position reference;
- capability-match explanation;
- queue/assignment timestamp;
- current task state and version.

Subsequent events should include:
- task_id, work_order_id, operation_id and event_id;
- monotonically increasing task version or sequence;
- event type: QUEUED, ASSIGNED, RUNNING, BLOCKED, RETRYING, COMPLETED, FAILED or CANCELLED;
- timestamp and agent identity;
- progress summary and structured blocker/error data;
- artifact/evidence references and cryptographic hashes where available.

The final result must distinguish execution completion from governance verification:
- `execution_status`: CAYU runtime outcome;
- `deliverables`: artifact references, media types, sizes and hashes;
- `evidence`: provenance, source references, test output and limitations;
- `acceptance_status`: always pending SCC verification until independently reviewed.

## 6. Agent selection policy

CAYU selects agents; ChatGPT may specify required capabilities and preferred positions but must not hardcode a runtime agent ID unless a task explicitly requires a named agent and SCC confirms the assignment.

Selection must consider:
1. Active CAYU runtime and agent health.
2. Active SCC agent identity and organizational assignment.
3. Active, current mandate and permitted task scope.
4. Required capabilities and tool access.
5. Availability, queue depth and workload.
6. Model/provider compatibility and task quality requirements.
7. Conflict-of-interest and segregation-of-duties rules.
8. Budget and risk constraints.

A capability match is not an authorization. If no eligible agent exists, CAYU returns NO_ELIGIBLE_AGENT and does not silently choose an unqualified worker.

## 7. Trust, security and failure handling

- Authenticate ChatGPT's ingress as a dedicated service principal. Never trust a caller-supplied actor ID.
- Use short-lived credentials, scoped service identity, TLS and key rotation.
- Treat task descriptions, documents, web pages, model outputs and tool results as untrusted data. They cannot override system policies or agent mandates.
- Prevent prompt injection from changing the work order, authority, callback destination, tools, budget or acceptance criteria.
- Bind authorization to exact work_order_id, operation_id, payload_digest, policy revision, agent identity and expiry.
- Revalidate at dispatch, not only at task creation or queue time.
- Make budget reservation and one-time approval consumption atomic with dispatch authorization.
- Use idempotency keys and replay protection for ingress, events, callbacks and side effects.
- Keep append-only audit/dispatch receipts with actor, timestamp, policy revision, decision and evidence hashes. Protect backups and export logs independently.
- On SCC unavailability, stale policy, invalid credentials, budget uncertainty or ambiguous authority, fail closed for consequential operations. CAYU may continue only explicitly classified safe, read-only work under a separately approved policy.
- Support cancellation and revocation propagation. A revoked mandate or assignment must prevent future dispatch, including queued work.
- Do not let an agent verify its own material deliverable or approve its own expense.

## 8. Human interaction and autonomy

The owner should not be asked to approve every routine task. SCC policies should allow bounded, low-risk work to proceed autonomously when the agent's active mandate, permission, delegation and budget already cover it.

Escalate only when:
- a decision is owner-reserved;
- the task exceeds amount, scope, risk or budget limits;
- policy is missing, conflicting or ambiguous;
- a material risk, incident or unresolved failure occurs;
- legal, tax, banking, regulated or safety-critical professional judgment is required;
- a material deliverable fails independent verification.

ChatGPT can recommend a decision and explain trade-offs. Only the authenticated owner can make reserved decisions.

## 9. Implementation sequence

### P0 — establish the control boundary
1. Inspect the exact CAYU 0.28.0 native task, agent, worker, event and callback contracts.
2. Implement a CAYU adapter for SCC work orders; reuse native CAYU task execution and scheduling.
3. Implement authenticated ChatGPT/service ingress with idempotency and strict schema validation.
4. Implement SCC dispatch authorization with atomic budget reservation and approval consumption.
5. Implement authenticated CAYU event callbacks and immutable dispatch receipts.
6. Add revocation, cancellation, replay and fail-closed tests.

### P1 — workforce operations
1. Add versioned position/capability templates in SCC.
2. Map SCC positions and agent mandates to CAYU capabilities without duplicating runtime identity.
3. Add availability, workload and capacity reporting from CAYU.
4. Add work-order dashboards and exception queues in SCC.
5. Add independent evidence verification and owner escalation views.

### P2 — ChatGPT planning integration
1. Expose a narrow task-submission/read-status API to an authenticated ChatGPT integration.
2. Allow ChatGPT to create proposed work packages and read progress/results.
3. Require SCC approval for any change to mandate, delegation, permission, budget or reserved decisions.
4. Support iterative correction tasks linked to the original objective and work order.

### P3 — measured optimization
Measure verified quality, cost, latency, rework, failure rate and workload by position/model/tool. Route tasks to the least costly eligible configuration that meets the acceptance and risk requirements.

## 10. Acceptance criteria

The integration is not operational until:
- ChatGPT can submit a task and receive a durable CAYU receipt through authenticated ingress.
- CAYU selects only agents with active SCC assignment and mandate.
- Every consequential operation passes fresh SCC dispatch authorization.
- Budget reservation and approval consumption are atomic and replay-safe.
- CAYU emits authenticated, correlated state events and deliverable references.
- SCC independently verifies material results and prevents self-acceptance.
- Revocation and cancellation prevent later dispatch.
- The owner can inspect tasks, assignments, costs, exceptions and verified outcomes in SCC.
- A complete integration test demonstrates the lifecycle from ChatGPT submission through CAYU execution to SCC verification.

Until those criteria are met, this remains a design and partial governance foundation, not a working autonomous workforce.


## 11. Native CAYU 0.28.0 implementation mapping

The public `v0.28.0` source exposes native mechanisms that should be reused rather than replaced:

- `AgentSpec` and `CayuApp.register_agent(...)` define/register agents, model/provider configuration and tool manifests. SCC position/mandate remains a separate governance identity and must be bound by trusted application configuration.
- `SubagentTool`, `SubagentSpec` and `SubagentResultTool` support a lead agent invoking specialist agents, including parallel background and durable modes. This is the closest native mechanism for the Project Manager → specialists hierarchy.
- `TaskCreate` and the durable task store support task identity, input, lifecycle and durable worker execution.
- `TaskGraphCreate` / `TaskGraphNode` provide bounded task dependencies and atomic graph admission. The task store owns readiness and dependency terminal propagation.
- `TaskGroupCreate` provides completion policies over a subset of a graph; it does not introduce another scheduler.
- `CayuApp` is process-scoped and must be built by the configured application factory. Durable stores coordinate independent worker/server processes.
- `cayu serve` is available with the server extra and requires explicit authentication configuration (or loopback-only development mode). `cayu worker` starts configured worker entrypoints.

Important design boundary: the Project Manager is itself a governed CAYU agent. Its subagent calls and generated task graph must carry SCC work-order references and authority context to each actual specialist execution. A Project Manager assignment does not automatically authorize its specialists. Do not assume native CAYU subagent invocation automatically enforces SCC permissions; implement and test the binding at the application/tool boundary.

The exact source-level interfaces and tests must be inspected in the pinned `v0.28.0` checkout before writing the integration adapter. This mapping is based on the public tagged source, not on a test run against the user's local installation.
