# SCC — Federated Trust and Ruflo Capability Adoption

## Decision

SCC adopts the federation trust-registry pattern selectively. It does not
install Ruflo, AgentDB, a second coordinator, or a second task/worker runtime.

SCC remains the authority for identity, project scope, capability grants,
suspension, revocation, and audit. CAYU remains the execution runtime.

## Existing SCC capabilities reused (no duplicate implementation)

- **Claims, leases and fencing:** `ExecutionGovernanceStore` in
  `src/scc_core/execution_governance.py` already owns bounded claims,
  monotonically increasing fencing tokens, concurrency limits and dispatch
  lifecycle transitions. No work-stealing queue is introduced.
- **Budget reservations and settlement:** `BudgetLedger` in
  `src/scc_core/budget_ledger.py` already reserves tokens/cost before
  submission, settles from trusted usage digests, and retains UNKNOWN holds.
  Ruflo-style cost controls must use this ledger, not another accounting DB.
- **Provenance and causal lineage:** project memory, source registry,
  candidate acceptance, contradiction evidence and lineage modules already
  preserve source digests and the path from evidence to accepted memory.
  The existing lineage is the base for causal queries; do not add AgentDB as a
  parallel memory store.
- **Evidence-based learning:** memory candidates require explicit review and
  acceptance. Extraction and contradiction evaluation remain proposals, not
  autonomous policy changes.

## New capability: FederatedPeerRegistry

`src/scc_core/federation_registry.py` adds an append-only trust registry for
external SCC peers and agents. It stores:

- issuer and subject identity;
- HTTPS endpoint (HTTP only for loopback development);
- credential key identifier and SHA-256 fingerprint (never the secret);
- explicit project allowlist and capability allowlist;
- ACTIVE, SUSPENDED or terminal REVOKED state;
- append-only registration and status-change events.

The registry supports exact idempotent registration, project/capability
authorization, suspension, revocation and event readback.

## Security boundary and non-goals

- A registry decision is **not** transport authentication. The caller must
  first validate the incoming credential with SCC's authenticated workload
  verifier and then pass the verified issuer/subject/key binding to
  `FederatedPeerRegistry.authorize`.
- The registry never stores shared secrets or private keys.
- It does not send network requests, accept callbacks, dispatch tasks, create
  CAYU agents, or grant execution authority.
- External peers receive only explicit project and capability scopes.
  Wildcard project scopes are rejected.
- External execution still requires the normal SCC authorization, budget,
  dispatch-intent and CAYU lifecycle.
- Revocation prevents future authorization decisions. It cannot cancel work
  already accepted by a remote runtime; that requires a separately governed
  cancellation/reconciliation operation.

## Integration sequence

1. Provision a peer credential out of band and register its issuer, subject,
   key ID and SHA-256 fingerprint in SCC.
2. Authenticate each request using SCC's existing workload credential
   verifier.
3. Resolve the authenticated identity to a registered peer.
4. Call the registry authorization check for the exact project and capability.
5. For any execution side effect, continue through SCC execution authorization,
   budget reservation, dispatch intent, claims and fencing.
6. Record the peer identity and registry decision in the enclosing operation
   evidence before any future network adapter is enabled.

## Cost, causal memory and learning

The current budget ledger is the accounting source of truth; the registry does
not duplicate usage amounts. Project memory and its source/acceptance/
contradiction lineage remain the evidence source. Any future cost-by-provider,
agent or model reporting must be a read projection over trusted settled
receipts and the existing budget ledger, not a second budget ledger.

Learning remains evidence-first: extracted patterns are candidates; acceptance
requires the existing review path. No automatic changes to SCC policy, peer
trust, permissions, agent mandates or model configuration are permitted.

## Validation boundary

The registry has unit tests for project isolation, exact idempotency, endpoint
policy, wildcard rejection, capability enforcement, suspension, terminal
revocation and append-only events. These tests are committed but have not been
executed in the target environment. No live federation, remote signature
verification, peer-to-peer transport or production deployment is claimed.

## Authenticated HTTP API

The SCC WSGI API exposes the registry only after its normal bearer boundary and
a verified workload principal have both succeeded:

- `POST /v1/federated-peers` — requires `federation:admin`; registers a peer
  with an explicit issuer, subject, endpoint, credential key ID/fingerprint,
  project list and capability list.
- `GET /v1/federated-peers` — requires `federation:admin`; lists peer
  metadata. Credential fingerprints are never returned.
- `POST /v1/federated-peers/{peer_id}/status` — requires
  `federation:admin`; suspends or revokes a peer with a reason.
- `GET /v1/federation/authorize?project_id=...&capability=...` — requires
  `federation:access`; binds the verified workload issuer, subject, key ID
  and SHA-256 fingerprint to the registered peer and checks the exact scope.

The workload verifier now carries the verified key ID and SHA-256 fingerprint
in the in-process `AuthenticatedPrincipal` contract. The raw credential secret
is not included in the principal or API response. These values are populated
only by `WorkloadTokenVerifier.resolve`; custom principal resolvers must
provide equivalent verified fields before they can authorize federated access.

### Required workload permissions

- SCC administrators: `federation:admin` for peer registration, listing,
  suspension and revocation.
- Federated workload: `federation:access` for project/capability checks.

A caller with `federation:access` cannot register or modify trust. A caller
with `federation:admin` does not automatically receive access to project
resources. A successful federation authorization is a scoped trust decision,
not permission to bypass ordinary SCC project, execution, budget or CAYU
dispatch controls.

## Budget attribution projection

`BudgetLedger.usage_attribution()` provides a read-only projection over the
existing settled/reserved ledger. It groups token and cost amounts by project,
authenticated execution principal, motor and reservation state. The protected
`GET /v1/budget/attribution` endpoint requires the explicit
`execution:budget:read` permission and optionally filters by project ID.

Provider/model attribution is deliberately reported as unavailable until SCC
receives a trusted provider usage receipt with those fields. The implementation
does not infer provider or model from a motor label, endpoint URL, or agent name.
No second accounting ledger is created.
