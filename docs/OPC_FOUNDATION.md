# OPC Foundation — One-Person Company operating model

## Core constitutional model

This foundation governs a **One-Person Company (OPC)**: one human owner
retains the company's legal ownership and non-transferable reserved authority,
while AI agents perform the company's delegated operational work. The agents
may collectively operate day-to-day workflows, but they do not become legal
owners, directors, shareholders, bank signatories or authenticated human
principals by virtue of their agent records.

The organizational chart is therefore an operational command structure, not
a multi-owner corporate governance board. Positions represent functions and
responsibilities; agents are assigned to those positions. A single agent may
hold more than one position only where the assignment and mandate model
explicitly permits it. The owner remains the final escalation point and
retains decisions that the policy marks as reserved.

The intended operating pattern is **human ownership with agent-operated
execution**:
- The owner establishes the company, strategy, risk appetite, budgets,
  reserved decisions and delegation boundaries.
- Agents plan and perform routine work within versioned mandates, active
  assignments, bounded delegations, available budgets and technical grants.
- Agents report evidence, metrics, deviations and risks; they cannot verify
  their own performance or decide owner-reserved escalations.
- High-risk, exceptional, legally binding or out-of-policy decisions return
  to the owner for an explicit decision.
- CAYU performs execution only after SCC governance gates are satisfied.

This is not a claim that an agent can legally represent the company. External
legal representation, tax obligations, banking authority, contracts and
regulatory duties remain subject to the applicable law and the owner's actual
legal status and instruments.

# OPC Foundation v1

## Scope

This module establishes the single-company OPC registry and policy decision
point for SCC. It is intentionally independent of execution engines. CAYU
remains an execution provider; SCC owns company structure, agent identity,
position assignments, grants, approvals and audit records.

## Domain invariants

- One OPC company per SCC database.
- One registered human owner per company.
- Agent identity is independent of provider and model reference.
- Every agent mandate is versioned and bound to an active organizational position.
- A contract records purpose, responsibilities, objectives, constraints and measurable indicators.
- A position is an organizational responsibility, not a permission set.
- Closing an assignment revokes its active mandate and prevents its position-bound grants from authorizing further actions.
- An agent receives permissions only through explicit grants bound to an
  active agent-position assignment.
- Authorization is default-deny and resource-scoped.
- Matching approval policies return REQUIRES_APPROVAL until the registered
  human owner approves an exact operation ID and payload digest.
- An approval can be consumed once, is optionally time-limited, and cannot be
  reused for a different operation or modified payload.
- Agents cannot approve their own requests or grant themselves permissions.
- All domain mutations and authorization decisions create audit events.

## Initial API

`OPCFoundation(database_path)`

- `create_company(legal_name, owner_name, country_code="PE", currency="PEN")`
- `create_org_unit(name, parent_id=None)`
- `get_organization_structure()`
- `create_position(code, title, mandate="", org_unit_id=None)`
- `register_agent(agent_key, display_name, provider=None, model_ref=None)`
- `assign_agent(agent_id, position_id)`
- `end_agent_assignment(assignment_id, ended_by, reason)`
- `grant_permission(agent_id, position_id, permission, resource_scope="*")`
- `add_approval_policy(permission, resource_scope="*")`
- `authorize(agent_id, permission, resource, operation_id=None, payload_digest=None)`
- `request_approval(agent_id, permission, resource, operation_id, payload_digest, expires_at=None)`
- `consume_approval(approval_id, operation_id, payload_digest)`
- `create_agent_contract(agent_id, position_id, purpose, responsibilities, objectives, constraints, metrics)`
- `get_active_agent_contract(agent_id, position_id)`
- `decide_approval(approval_id, approved, decided_by, note="")`
- `revoke_permission(grant_id)`
- `set_agent_status(agent_id, status)`
- `list_audit_events(limit=100)`

## Run tests

From the repository root:

```bash
PYTHONPATH=src python -m unittest discover -s tests -p 'test_opc_foundation.py' -v
```

No third-party runtime dependency is required by this foundation module.

## Explicit limitations

This is a first backend foundation, not a complete ERP, accounting system,
legal compliance engine, agent executor, or production identity provider.
The organization query returns a hierarchical tree of organizational units,
positions and active agent occupants. Duplicate unit names under the same
parent are rejected.

The initial SQLite audit table is append-only by application convention,
not cryptographically tamper-evident against a database administrator.
Approval is a governance gate. The dispatch service must verify the decision
and atomically consume its approval immediately before execution. The current
`decided_by` argument is only an identity comparison, not authentication; a
trusted API layer must derive the owner principal from an authenticated session.
The migration to schema version 2 adds operation-bound approval fields. Do not
connect money movement, signing, production deployment or destructive tools
until those integrations have their own tested enforcement and owner authentication.

## Next implementation increments

1. Integrate this module with the existing SCC persistence and authorization
   services after repository reconciliation; do not create parallel sources
   of truth.
2. Replace caller-supplied owner IDs with authenticated owner principals at the API boundary.
3. Add policy versioning and bind approvals to the exact policy revision.
4. Add agent performance contracts and independent audit workflows.
5. Expose and enforce bounded decision delegations at the authenticated API and CAYU dispatch boundary.
6. Expose API and Cockpit views only after backend contracts are integrated.


## Agent performance evidence

The performance layer records observations against metric identifiers declared
in the agent's active, versioned contract. Each agent/contract/metric/period has
one observation; a correction requires a separately designed, auditable
amendment workflow rather than overwriting the original claim.

- \`record_metric_observation(...)\` creates a PENDING claim.
- \`verify_metric_observation(...)\` requires an independent verifier identity
  and a non-empty evidence reference before an observation becomes VERIFIED.
- \`reject_metric_observation(...)\` records a rejection reason.
- \`get_agent_performance_summary(...)\` counts only VERIFIED observations as
  achieved evidence. Pending and rejected claims remain visible separately.

Evidence references are identifiers, not proof that a file is authentic or
accessible. The API must authenticate verifiers and validate evidence
provenance. The module does not infer performance scores or target attainment;
metric semantics, units, directionality and acceptance thresholds must be
defined explicitly before automated scoring is introduced.


## Periodic performance reviews

A review is a human-authored assessment for one agent, contract and period.
Creation freezes a snapshot containing only VERIFIED metric observations for
that exact period. Pending and rejected claims are excluded. The review also
records findings, strengths, gaps and recommendations; no generic numeric
score is calculated because metric meaning and direction differ by role.

- \`create_performance_review(...)\` creates one review per agent/contract/period.
- \`get_performance_reviews(...)\` retrieves the review history and frozen evidence.
- Review snapshots are immutable through this API. Corrections should be handled
  as a separately audited amendment process, not by rewriting a prior review.

The reviewer ID is an audit attribution field, not authentication or proof of
review authority. The authenticated API must enforce who may evaluate an agent.


## Corporate and departmental objectives

Objectives are separate governance records, not copies of an agent contract's
local objective notes. They support three levels: STRATEGIC, TACTICAL and
OPERATIONAL, with explicit COMPANY, ORG_UNIT, POSITION or AGENT scope. A child
must be at a lower hierarchy level and remain within its parent's scope.
Objective assignment does not grant permissions or execution authority.

The lifecycle is DRAFT -> ACTIVE -> ON_HOLD -> ACTIVE, with terminal
ACHIEVED or CANCELLED states. Invalid transitions are rejected and audited.

- `create_objective(...)` creates a scoped objective and optional parent link.
- `set_objective_status(...)` enforces the lifecycle.
- `link_objective_metric(...)` maps a declared contract metric to an objective.
- `get_objective_progress(...)` returns only VERIFIED observations for linked
  metrics. It deliberately does not compute a percentage or combine
  heterogeneous metrics into a synthetic score.

Metric links are evidence mappings, not claims that unlike units are
interchangeable. A future planning layer must define targets, units,
directionality, weighting and acceptance rules before calculating attainment.


## Risk register and corrective action control

The OPC Foundation includes an organizational risk register. Each risk is
linked optionally to a corporate objective and records category, accountable
owner reference, due date, response strategy (AVOID, MITIGATE, TRANSFER or
ACCEPT), likelihood and impact on a 1–5 scale. The inherent exposure is
reported as likelihood × impact (1–25). A residual score is available only
after both residual dimensions are recorded. Closing a risk requires a
residual assessment.

- `create_risk(...)` registers a risk in the company's scope.
- `update_risk_assessment(...)` records reassessment, treatment and status.
- `list_risks(...)` returns risks ordered by inherent exposure.

Corrective actions must reference at least one risk or objective. They carry
a type (CORRECTIVE, PREVENTIVE or CONTINGENCY), assignee reference, due date
and controlled lifecycle:

`PROPOSED -> APPROVED -> IN_PROGRESS -> COMPLETED`

A proposal may also be cancelled before completion. Completion requires an
evidence reference. The reference is a pointer, not proof that the artifact
is authentic or retrievable.

- `create_corrective_action(...)` creates a proposal; it does not execute it.
- `transition_corrective_action(...)` records lifecycle changes.
- `list_corrective_actions(...)` supports filtering by status, risk or objective.

**Security boundary:** this persistence layer records actor identifiers but
does not authenticate them. The SCC API must derive the actor from an
authenticated principal and enforce the authority to approve actions, verify
evidence, change risk status and assign work. CAYU dispatch must separately
check permissions and consume any operation-bound approval immediately before
execution. No risk or corrective-action record grants execution permissions.

**Scoring limitation:** likelihood × impact is a simple ordinal prioritization
index, not a probability, monetary loss estimate or calibrated risk model.
The organization must define rating criteria and acceptance thresholds before
using it for automated decisions.


## Objective deviation and supervision records

The supervision layer records a deviation against a specific corporate objective
and period. A deviation may optionally reference a risk already registered in
the same company. Severity is categorical (LOW, MODERATE, HIGH, CRITICAL);
it is not a probability or a synthetic performance score.

Expected and actual values are optional JSON evidence fields and must be
provided together. The module stores them without calculating a generic
variance percentage because metrics may use incompatible units or directions.
A deviation records its type, description, cause, accountable owner reference,
due date and evidence pointer.

Lifecycle:

`OPEN -> UNDER_REVIEW -> ACTION_PROPOSED -> ADDRESSED -> CLOSED`

The review path may move between UNDER_REVIEW and ACTION_PROPOSED; OPEN may
also be WAIVED. Addressing, waiving or closing requires a resolution evidence
reference. Reopening a resolved/waived record returns it to UNDER_REVIEW.

- `record_objective_deviation(...)` records the variance.
- `transition_objective_deviation(...)` enforces the lifecycle.
- `list_objective_deviations(...)` filters by objective, risk, status, severity
  or period.
- `create_corrective_action(..., deviation_id=...)` can create a proposal
  directly from a deviation; the objective is inherited from that deviation.

A deviation or corrective-action proposal does not grant permissions or
trigger execution. SCC must authenticate and authorize each transition.
CAYU remains responsible for executing only separately authorized and
approved operations. Evidence references are pointers, not proof of provenance.


## Executive escalation inbox

The OPC records matters that require a reserved owner decision without
delegating the legal decision to an agent. An escalation must reference at
least one existing objective, risk, deviation or corrective action from the
same company. It records the question to decide, rationale, priority, requester
and due date.

- `create_executive_escalation(...)` creates an OPEN decision request.
- `acknowledge_executive_escalation(...)` records receipt.
- `decide_executive_escalation(...)` records APPROVE, REJECT, DEFER,
  ACCEPT_RISK or OTHER.
- `dismiss_executive_escalation(...)` closes a request without an approval.
- `list_executive_escalations(...)` returns the inbox ordered by priority
  and due date.

Only the registered owner ID is accepted by the persistence method for a
decision or dismissal. This is a consistency guard, not authentication:
the SCC API must derive the actor from a verified owner session and must not
trust caller-supplied IDs. Agents may raise escalations and acknowledge
receipt, but they cannot decide them. Recording a decision does not execute
anything; any resulting operation must pass normal permission checks and
consume its operation-bound approval at CAYU dispatch time.


## Combined governed-operation evaluation

`evaluate_governed_operation(...)` evaluates the three independent gates
needed before an agent-operated financial operation can proceed:

1. **Delegated decision authority:** active agent, assignment, mandate,
   decision type, resource scope and delegation limit.
2. **Technical execution permission:** the existing permission grant and any
   operation-bound owner approval policy.
3. **Budget capacity:** active budget, company, applicable scope, valid period,
   currency and remaining unspent/unreserved capacity.

The method returns each gate separately and denies the combined decision if
any gate is not `ALLOW`. It is a read/evaluation operation only: it does not
create a reservation, purchase, payment or external side effect. A subsequent
dispatch workflow must re-evaluate immediately before dispatch, create a
reservation under its own atomic control, and consume any required
operation-bound approval. The current evaluator and the later reservation are
not yet one atomic transaction; concurrent spending therefore requires a
dedicated transactional dispatch/reservation service before production use.

For an OPC, this allows agents to operate autonomously inside owner-defined
limits without transferring legal ownership or reserved authority to them.
It does not eliminate the owner's legal responsibilities.

## Budget allocation and resource control

The budget ledger separates allocation, reservation and evidenced expenditure.
A new budget is created in `DRAFT` and cannot be used until the registered
owner activates it. Budgets are scoped to the company, an organizational unit,
a position, an agent or a corporate objective, and use the company's base
currency. Periods are stored as ISO dates or timestamps.

- `create_budget(...)` creates a draft allocation; it does not authorize spend.
- `activate_budget(...)` and `close_budget(...)` require the registered
  owner identifier at the persistence layer. The API must authenticate that
  identity; a caller-supplied string is not authentication.
- `reserve_budget(...)` reserves available capacity for a reference. It does
  not place an order, make a purchase or release payment.
- `record_budget_expense(...)` records evidenced expenditure against a
  reservation and cannot exceed its remaining balance.
- `release_budget_reservation(...)` releases only the unused balance.
- `get_budget_summary(...)` reports allocation, evidenced expenses,
  remaining reservations and available capacity.

The available balance is allocation minus recorded expenses minus unconsumed
reservation balances. Expenses require a non-empty evidence reference; that
reference is a pointer, not proof that the document is authentic or accessible.
Duplicate reservation and expense references are rejected within a budget.
The ledger records financial governance facts; it does not connect to banks,
accounting systems, procurement systems or payment rails.

**Control boundary:** budget availability is not a decision delegation, an
execution permission, an approval to contract, or payment authorization.
The API and CAYU dispatch must independently enforce identity, delegation,
permission and any operation-bound approval before execution. This initial
ledger does not implement tax, accrual accounting, exchange-rate conversion,
multi-currency consolidation, carry-forward, or automatic budget transfers.

## Delegated decision authority and limits

Delegations define bounded decision authority; they do not grant tool or
execution permissions. The existing agent-position permission grant remains a
separate mandatory gate. A CAYU dispatch must check both governance authority
and execution permission, then consume any required operation-bound approval
immediately before execution.

- `grant_delegation(...)` records a delegation to one agent or one position,
  for an exact decision type and exact resource (or wildcard) scope.
- `evaluate_delegated_decision(...)` evaluates the current agent status,
  active assignment, active mandate, delegation scope, dates and supported
  limits. Missing or ambiguous matches are denied.
- `set_delegation_status(...)` suspends, reactivates or revokes a delegation;
  revocation is terminal and status is rechecked on every evaluation.

The initial limit vocabulary is intentionally narrow: `max_amount` and
`currency` must appear together, and the currency must match the company's
base currency. The boundary is inclusive. No currency conversion, arbitrary
JSON expressions, scripts, or implicit policy inheritance are evaluated.
Only one matching delegation may apply; simultaneous agent and position
delegations are treated as ambiguous and denied rather than resolved by
guesswork.

Company ownership, legal commitments, contract signing, bank-account
administration, payment release, company administration and unbounded spend
are reserved to the human owner and cannot be delegated through this module.
The list is a conservative initial policy, not a complete legal taxonomy.

**Security boundary:** the persistence methods record actor identifiers but
do not authenticate them. The API must authenticate the owner before granting,
suspending, reactivating or revoking delegations. A caller-supplied
`granted_by` or `changed_by` string is not proof of owner identity. This
module evaluates decision authority only; it does not authorize or execute
the corresponding operation. The dispatch layer must independently enforce
the existing permission grant and approval-consumption contract.

## Executive supervision summary

`get_executive_supervision_summary()` returns separate counts by lifecycle
state for objectives, unresolved deviations, risks, corrective actions and
executive escalations. It also exposes the critical unresolved deviations and
the decisions awaiting the owner. The method deliberately does not calculate
a single organizational health score: the underlying categories have
different meanings and must not be collapsed into an unsupported KPI.


## Governed agent work orders and operating cycle

SCC work orders are governance records and dispatch contracts, not a second
workflow or execution engine. The intended OPC operating cycle is:

1. The human owner defines strategy, risk appetite, reserved decisions,
   delegations and approved budgets.
2. SCC records strategic, tactical and operational objectives.
3. SCC creates a bounded work order linked to an active objective, agent,
   organizational position, versioned mandate and budget.
4. SCC evaluates delegated decision authority, technical permission and
   available budget. An AUTHORIZED work order is only pre-authorized.
5. CAYU remains the execution engine. Its trusted integration must re-evaluate
   all gates immediately before dispatch, reserve capacity atomically and
   consume any operation-bound approval in the same dispatch boundary.
6. The assigned agent submits an evidence reference. Submission moves the
   order to AWAITING_VERIFICATION; it is not acceptance.
7. A verifier distinct from the executing agent accepts or rejects the result.
8. SCC records the outcome; blocked, exceptional or reserved matters are
   escalated to the human owner.

The initial lifecycle is PROPOSED, AUTHORIZED, DISPATCHED,
AWAITING_VERIFICATION, VERIFIED, REJECTED, ESCALATED or CANCELLED.
create_work_order() validates the active objective, agent assignment,
position-bound mandate and same-company budget. authorize_work_order()
evaluates the existing governance gates but does not reserve money or execute.
record_work_order_dispatch() records a CAYU dispatch receipt tied to the
same operation ID. submit_work_order_result() records the assigned
agent's evidence pointer. verify_work_order() prevents executor
self-verification. escalate_work_order() routes an unresolved matter for
owner attention.

**Production boundary:** these persistence methods record actor identifiers;
they do not authenticate the owner, verifier or CAYU callback. The API must
authenticate each principal and authorize each transition. The current
pre-authorization and later dispatch receipt are not atomic. CAYU dispatch
must independently re-evaluate delegation, permission, budget and approval,
then atomically reserve budget capacity and consume approval before executing.
Do not treat an AUTHORIZED state as a durable permission to dispatch later.
Evidence references are pointers, not proof of authenticity or completeness.
