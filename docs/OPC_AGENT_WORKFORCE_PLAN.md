# OPC Agent Workforce Plan

## Operating principle

This is a single-owner company. The human owner retains ownership, legal authority, reserved decisions, risk appetite and final accountability. Agents are operational identities assigned to governed positions; they are not legal persons, directors, shareholders, bank signatories or authenticated principals.

SCC governs objectives, positions, mandates, permissions, delegations, budgets, work orders, risks, audit and verification. CAYU remains the sole execution core for agents, models, workers, tools, memory and task execution. Do not duplicate CAYU's scheduler or runtime inside SCC.

## Functional organization

| Unit | Position | Scope |
|---|---|---|
| Executive Office | General Coordinator | Convert owner strategy into objectives, coordinate agents, report exceptions |
| Administration | Administrative Operations | Documents, agenda, records, supplier requests, purchasing preparation |
| Finance | Financial Planning Analyst | Cash forecasts, budgets, receivables/payables monitoring, variance analysis |
| Accounting | Accounting Operations Analyst | Document intake, coding proposals, reconciliations, draft journals and close workpapers |
| Commercial | Sales & Customer Operations | Leads, CRM, quotations within policy, customer follow-up |
| Marketing | Marketing & Market Intelligence | Market research, content plans, campaign analytics |
| Production | Project/Delivery Manager | Scope, milestones, dependencies, quality gates, delivery reporting |
| Specialist Pool | Architecture & Urbanism | Feasibility, planning, design, technical reports |
| Specialist Pool | Software & Systems | Requirements, coding tasks, testing, deployment proposals |
| Specialist Pool | AI & Data | Model evaluation, retrieval, analytics, automation |
| Assurance | Independent Reviewer | Verify evidence, reconciliations and deliverables |

This is a functional chart, not a conventional board. The General Coordinator is an agent and cannot override the owner or grant itself authority.

## Role mandates and boundaries

### General Coordinator
May decompose approved objectives, propose work orders, coordinate active positions, monitor due dates and prepare owner reports. Cannot change strategy, risk appetite, budgets, delegations or owner-reserved decisions; cannot approve its own work.

### Administrative Operations
May classify documents, maintain registers, schedule work, request quotations and track suppliers. Cannot sign contracts, release payments, alter bank beneficiaries or commit the company beyond explicit purchasing delegation.

### Financial Planning Analyst
May forecast cash flow, monitor budgets, receivables and payables, analyze variances and prepare payment batches for review. Cannot initiate/release bank transfers, change credentials or beneficiaries, borrow, invest or change bank mandates.

### Accounting Operations Analyst
May ingest invoices and statements, propose account codes, prepare reconciliations, draft journals and assemble tax workpapers. Cannot invent evidence, silently alter source documents, sign statutory returns or finalize professional judgments without qualified review. A qualified Peruvian accountant must perform review and professional/signature duties where applicable.

### Sales & Customer Operations
May qualify leads, maintain CRM, draft proposals and issue standard quotations only within owner-approved price and discount rules. Cannot bind the company to non-standard terms, guarantees, credit or contracts.

### Marketing & Market Intelligence
May research markets, prepare campaigns and analyze performance. Publication of sensitive claims, external commitments and campaign spend require policy-defined controls.

### Project/Delivery Manager
May turn approved scopes into milestones and work packages, coordinate specialists and prepare change requests. Cannot approve scope or price changes beyond delegation or self-certify high-risk technical work.

### Specialist agents
Architecture, urbanism, software, AI/data, research and other specialists should be invoked per task until measured workload justifies permanent staffing. Deliverables must include sources, assumptions, limitations and test/evidence records. Regulated, safety-critical or professional outputs require qualified human review before signature, filing, construction or external reliance.

### Independent Reviewer
Must be a distinct agent identity or the owner, never the executor. For high-risk legal, tax, financial, security or safety matters, use qualified human review. Verification checks artifacts against acceptance criteria, not the executor's narrative alone.

## Recommended staffing stages

### Stage A — minimum viable workforce
Start with six identities:
1. General Coordinator.
2. Administrative Operations.
3. Finance Analyst.
4. Accounting Operations.
5. Combined Commercial & Marketing.
6. Independent Reviewer.

Invoke architecture, software, AI and other specialists on demand. Do not create a permanent agent for every discipline.

### Stage B — split by workload and risk
Separate Sales from Marketing; add Project/Delivery Manager; create dedicated Architecture/Urbanism, Software and AI/Data specialists. Separate finance preparation from treasury monitoring if transaction volume grows.

### Stage C — scale from measured bottlenecks
Create positions only when sustained volume, latency, error/rework rate, expertise requirements or segregation-of-duties risk justify them. Keep agent identity and mandate independent from model/provider so the model can change without changing the job.

## Segregation of duties

- The purchase requester cannot be the sole approver or payment releaser.
- The accounting preparer cannot independently approve its own reconciliation or journal batch.
- The executor cannot independently accept its own deliverable.
- The payment-batch preparer cannot release the bank transfer.
- The identity administrator cannot approve its own access elevation.
- The coordinator cannot grant permissions, delegations or budget increases to itself.
- No agent can perform owner-reserved decisions.

For routine low-risk work, a separate reviewer agent can provide control separation. This is not a substitute for qualified professional assurance where required.

## Delegation matrix

| Activity | Default agent authority | Required control |
|---|---|---|
| Read operational records | Scoped read-only | Data minimization and audit |
| Draft documents | Prepare only | Approved templates; no signature |
| Request quotations | Within policy | No purchase commitment |
| Routine purchase | Only bounded category, supplier, amount and budget | Work order + delegation + permission + budget reservation |
| Expense recording | Submit evidence | Independent transaction/document verification |
| Accounting entries | Draft only | Reviewer approval before posting/finalization |
| Bank reconciliation | Prepare | Separate review for material differences |
| Payment release | No default agent authority | Owner-controlled bank release |
| Tax/statutory filing | No default agent authority | Qualified professional/owner as required |
| Contract signing/legal commitment | Owner reserved | Human signature and legal review |
| Change budget/delegation/permissions | No self-service | Authenticated owner approval |

Avoid wildcard resource scopes for finance, accounting, payments, legal and identity administration.

## Work assignment cycle

1. Owner defines strategy, risk appetite, reserved decisions and budget envelopes.
2. SCC records approved strategic, tactical and operational objectives.
3. Position mandates, delegations, permissions and budgets are established.
4. Coordinator or department agent proposes a work order with scope, acceptance criteria, amount, resource, operation ID and payload digest.
5. SCC evaluates delegation, technical permission and budget.
6. CAYU revalidates all gates immediately before dispatch; budget reservation and approval consumption must be atomic before side effects.
7. CAYU executes and returns an operation receipt.
8. Executor submits evidence; SCC moves the order to awaiting verification.
9. An independent reviewer validates actual artifacts and acceptance criteria.
10. SCC records verified outcomes, metrics, deviations, risks and corrective actions.
11. Only reserved, out-of-policy, high-risk or unresolved matters escalate to the owner.

An AUTHORIZED work order is not a perpetual execution token. It must expire or be re-evaluated at dispatch. An agent cannot claim execution by changing an SCC status.

## Finance and accounting cadence

**Daily:** collect invoices, receipts and bank statements; detect duplicates/missing support; update cash forecast and due dates; flag liquidity and budget risks.

**Weekly:** reconcile bank activity to source documents; review receivable/payable aging; produce budget-versus-actual and cash runway reports; prepare payment proposals without releasing funds; review material variances.

**Monthly:** prepare draft close package and schedules; reconcile relevant balances; assemble tax workpapers and unresolved judgments; obtain qualified accountant review and owner decisions; freeze the evidence set and record corrections as traceable amendments.

Every monetary record must identify currency, period, source, status (forecast/committed/paid/reconciled), evidence reference and reviewer. A forecast is not cash; an invoice is not proof of payment; a payment instruction is not proof of settlement.

## Agent mandate contract

Each position's versioned mandate should specify purpose, accountable outcomes, responsibilities, exclusions, permitted data/resources, tools, decision types, amount limits and currency, budget, validity, approval/escalation triggers, metrics with units and evidence sources, verification requirements, model constraints and revision history.

Avoid vague metrics such as "be productive". Prefer verified reconciliations completed, forecast error by period, on-time delivery, defect/rework rate, overdue receivables detected and customer response time.

## SCC/CAYU implementation backlog

### P0 — before real financial operations
- Authenticate owner, agent, verifier and CAYU service identities at the API boundary.
- Implement atomic dispatch authorization: re-evaluate delegation, permission, approval and budget; reserve funds and consume approval in one transaction.
- Add expiry, idempotency, replay protection and immutable dispatch receipts.
- Add evidence metadata, content hashes, provenance and access control; references alone are insufficient.
- Enforce segregation-of-duties in authorization.
- Test audit export and backup/restore.

### P1 — workforce foundation
- Add versioned position templates and role capability catalogue.
- Validate mandates against position responsibilities and permission/delegation profiles.
- Add workload/capacity, availability and assignment constraints.
- Add dashboards for objectives, work orders, budgets, exceptions and verified outcomes.
- Add onboarding/offboarding and automatic access revocation on assignment end.

### P2 — business operations
- Document intake and classification.
- Accounting workpapers, bank reconciliation and receivable/payable aging.
- Sales pipeline, quotation controls and customer follow-up.
- Project milestones, change requests and acceptance packages.
- Integrations only after ownership, authentication, audit and recovery are defined.

### P3 — optimization
- Measure cost, latency, quality, rework and model reliability by role.
- Route to the least costly model that meets role quality and tool requirements.
- Use stronger models or human review for high-risk work.
- Add permanent positions only when utilization justifies them.

## Acceptance criteria

The workforce is operational only when every agent has an active identity, position, mandate and bounded access; every material task has an objective, work order and acceptance criteria; external side effects pass fresh CAYU authorization; expenses are evidenced and reconciled; no agent accepts its own material work; owner-reserved decisions are inaccessible to agents; and the owner can see cash, commitments, budget deviations, delivery status and pending decisions in SCC.

## Limits

This is an operating and software-governance design, not legal advice or a substitute for current Peruvian accounting, tax, labor, privacy, banking or professional requirements. Map activities to applicable obligations and obtain qualified local review before live operation. The owner remains accountable for the company and delegations.
