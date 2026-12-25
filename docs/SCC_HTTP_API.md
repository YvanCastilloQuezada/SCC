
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


## Motor Registry HTTP control plane

The API initializes `MotorRegistry` against the same file-backed SQLite
database used by `SCCService`. Worker lifecycle mutation is rejected unless
the trusted principal resolver authenticates the workload and
`assert_principal_binding` confirms that its issuer/subject maps to the
same active motor persisted on the dispatch intent. A caller-supplied
`motor_id` or worker name is not identity evidence.

Motor administration requires the separate
`execution:motors:admin` permission:

- `POST /v1/motors`: `{ "motor_id", "motor_type" }`
- `POST /v1/motor-bindings`: `{ "issuer", "principal_id", "motor_id" }`
- `POST /v1/motor-bindings/revoke`: `{ "issuer", "principal_id", "reason" }`
- `POST /v1/motors/{motor_id}/status`: `{ "status", "reason" }`

The audit actor is derived from the authenticated principal's issuer and
subject, never from request JSON. No self-enrollment endpoint exists.

For general operation dispatch, the request's `target_motor_id` is only a
requested destination. SCC first requires that destination to exist and be
ACTIVE in the registry, then passes the exact destination to the injected
execution policy. The policy must independently authorize that motor for
the principal, project, plan, task, action and request digest. A registry
lookup alone is not a dispatch authorization. For the opportunity-intent
route, the target comes from the already-persisted `DispatchIntent.motor_id`,
not from the dispatch request body, and SCC checks that motor is ACTIVE
before submitting to CAYU.

A dispatcher principal is not required to be a worker principal and need
not carry a workload motor binding. Worker lifecycle endpoints still
require `execution:worker` plus a persisted workload binding. The trusted
principal resolver remains a deployment-provided authentication boundary;
this API module does not verify credentials or provision production
administrators by itself.

### Immutable authorization-to-motor binding

New execution authorizations persist the exact `motor_id` evaluated by the SCC execution policy. The motor is part of the authorization record, not merely a dispatch-intent attribute. When an intent is created, SCC requires the requested motor to match the authorization's persisted motor; a missing motor binding on a legacy authorization fails closed. The intent retains the same motor binding, and the opportunity dispatch path verifies that the authorization and intent still identify the same motor before forwarding to CAYU.

The authorization read projection exposes `motor_id` so downstream verifiers can compare the authorization and intent without trusting a caller-supplied destination. The request digest also includes the motor identifier for governed dispatch idempotency.

Schema version 5 adds nullable `execution_authorizations.motor_id` to preserve existing records during migration. Existing authorizations are not silently assigned to a motor and cannot create a new motor-bound intent until a new authorization is issued. New governed dispatches must persist a non-empty motor identifier.

This is an authorization binding, not a complete atomic motor-lifecycle fence. Suspension/revocation races between registry validation and runtime submission remain a separate hardening item.


## Generation-bound motor dispatch permits (registry primitive)

The Motor Registry now persists a lifecycle generation on each motor and
single-use dispatch permits in the canonical SCC database. A permit binds
an immutable permit ID, dispatch-intent ID, motor ID, request digest, motor
generation, expiry and creator. Reissuing the same permit ID with identical
content is idempotent; reusing it with different content is a conflict.

Issuance is serialized with motor status changes using SQLite
`BEGIN IMMEDIATE`. A permit can be consumed only while the motor remains
ACTIVE and its lifecycle generation still matches the generation captured
at issuance. Consumption is atomic and idempotent for the exact same permit
and scope. Suspending or revoking a motor increments its generation and
invalidates all still-ISSUED permits in the same transaction. Reactivation
also changes the generation, so an old permit cannot become valid again.

**HTTP integration:** SCC exposes `POST /v1/motor-dispatch-permits/{permit_id}/consume`.
It requires the trusted worker resolver, `execution:worker`, an active SCC
workload binding and an exact motor match. The opportunity dispatch route
issues a deterministic permit ID bound to the intent and passes that ID and
consume path to CAYU. The CAYU adapter must call this endpoint immediately
before creating or accepting its deterministic native task. The endpoint
must not be replaced by a prior GET or a caller-supplied status assertion.

**Remaining integration boundary:** SCC-CAYU PR #7 has not yet been updated
to consume this permit. Until that adapter change is implemented and tested,
the end-to-end dispatch gate is incomplete and the race-free admission
guarantee must not be claimed. A task whose permit was consumed before a
subsequent motor suspension was validly admitted; stopping already accepted
work requires a separate cancellation/revocation protocol.

This design deliberately does not hold an SCC SQLite transaction open
across network I/O and does not duplicate CAYU's native task store, worker
leases or recovery journal.


### Permit consumption endpoint

`POST /v1/motor-dispatch-permits/{permit_id}/consume`

The trusted workload principal must carry `execution:worker` and resolve
through SCC's active issuer/subject-to-motor binding. Request body is exactly:

```json
{
  "intent_id": "<SCC dispatch intent>",
  "motor_id": "<SCC-bound motor>",
  "request_digest": "<canonical request digest>"
}
```

The path permit ID and all three body values must match the persisted permit.
The worker's SCC-bound motor must equal the request motor. Consumption is
atomic; exact retries return the already-consumed record, while mismatches,
expired permits, invalidated permits and cross-motor attempts fail closed.
The endpoint returns the permit ID, scope, generation, status and consumption
timestamp. It does not create or execute a CAYU task.


## Per-workload credential verification

The WSGI app can now resolve worker identity itself when
`principal_resolver` is omitted and `SCC_WORKLOAD_TOKEN_KEYS` is configured.
The verifier is implemented in `scc_core.workload_auth.WorkloadTokenVerifier`.
It uses HMAC-SHA256 signed, short-lived, one-request credentials and persists
used token IDs in the canonical SCC SQLite database to reject replay.

The existing `Authorization: Bearer <SCC_SERVICE_TOKEN>` remains a coarse
service/network gate. Worker lifecycle and dispatch-permit consumption also
require `X-SCC-Workload-Token: <signed-token>`. Possession of the shared
service bearer alone is insufficient.

Configure `SCC_WORKLOAD_TOKEN_KEYS` as a protected runtime environment
variable containing a JSON object keyed by key ID. Each entry has:
`secret` (at least 32 random bytes represented as a string),
`issuer`, `principal_id`, `motor_id`, and an explicit server-side
`permissions` array. Example structure (placeholders only; never use these
values as production secrets):

```json
{
  "cayu-worker-key-2026-01": {
    "secret": "<unique-random-secret-at-least-32-bytes>",
    "issuer": "scc-workloads",
    "principal_id": "cayu-worker",
    "motor_id": "motor-cayu-01",
    "permissions": ["execution:worker"]
  },
  "opencode-worker-key-2026-01": {
    "secret": "<different-unique-random-secret-at-least-32-bytes>",
    "issuer": "scc-workloads",
    "principal_id": "opencode-worker",
    "motor_id": "motor-opencode-01",
    "permissions": ["execution:worker"]
  }
}
```

Optional `SCC_WORKLOAD_TOKEN_AUDIENCE` defaults to `scc-workload-api`.
Tokens carry `iss`, `sub`, `motor_id`, `aud`, `iat`, `exp`, and a
random `jti`. The key configuration, not the token, supplies permissions and
the authoritative subject/motor mapping. Tokens are limited to 300 seconds;
the issuer helper defaults to 60 seconds. Each HTTP request must receive a
fresh token because the verifier consumes `jti` atomically in SQLite.
A retried HTTP operation must be re-signed with a new token; the underlying
SCC lifecycle operation retains its own idempotency/fencing semantics.

The workload must send both headers:
- `Authorization: Bearer <SCC_SERVICE_TOKEN>`
- `X-SCC-Workload-Token: <fresh-signed-workload-token>`

The helper `scc_core.workload_auth.issue_workload_token` creates the compact
token for a workload-side integration. Keep each workload secret outside
GitHub and inject it into the workload process and SCC runtime through
separate secret-management channels. Do not copy one motor's key to another.

Provision the matching issuer/subject/motor tuple in SCC's Motor Registry
before enabling the workload. Key rotation uses a new key ID and secret;
remove the old key from the SCC runtime configuration only after all callers
have rotated. Revoking the Motor Registry binding or suspending the motor
continues to deny the principal even if its HMAC key remains configured.

If `SCC_WORKLOAD_TOKEN_KEYS` is absent, no built-in workload verifier is
activated. Protected routes fail closed unless an explicitly supplied trusted
`principal_resolver` is provided. Never trust a plain request header as an
identity assertion without validating this signature.
