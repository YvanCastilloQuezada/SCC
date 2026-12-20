
## SCC execution Motor Registry (implementation boundary)

SCC's persistent Motor Registry is stored in the same canonical SCC SQLite
database as the existing service data. It owns motor records, workload
principal-to-motor bindings, lifecycle status and append-only audit events.
It does not authenticate credentials: a trusted credential verifier must
first establish the issuer and stable principal subject.

A workload binding is keyed by the verified pair `(issuer, principal_id)`.
At most one active motor binding may exist for that pair. Revocation closes
the binding record; a later assignment is a new audited binding, never an
in-place rewrite. A suspended or revoked motor cannot resolve an active
workload. Revoked motors cannot be reactivated.

The registry's `assert_principal_binding` operation compares the motor
assertion in the immutable AuthenticatedPrincipal with SCC's persisted
binding. This comparison is additional to authentication, not a substitute
for it. The production API must invoke this check after the trusted resolver
and before dispatch or worker lifecycle mutation. Registry methods are not
HTTP routes and do not expose unauthenticated self-service enrollment.

Provisioning and reassignment must be performed by an SCC control-plane
administrator with a dedicated `execution:motors:admin` permission in the
API integration. Bootstrap credentials and their secure delivery are
deployment concerns and are not embedded in the repository. No default
binding is inferred from worker name, model endpoint, GPU or request body.
