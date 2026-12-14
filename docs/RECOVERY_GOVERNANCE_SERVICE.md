# SCC — Recovery Governance Service

## Purpose

`RecoveryGovernanceService` is the transport-agnostic application boundary for
recovery planning, approval creation, approval revocation, and approved execution.
It does not authenticate credentials and does not expose HTTP routes.

## Trusted principal contract

The caller must pass an `AuthenticatedPrincipal` created by trusted authentication
middleware. Never construct it from request-body fields, query parameters, or
unverified headers.

The principal contains:
- `principal_id`: stable identity from the authenticator.
- `issuer`: identity provider or trusted authentication component.
- `permissions`: immutable set of granted SCC permissions.

The service rejects arbitrary dictionaries and objects in place of the principal.
This is a domain boundary, not a cryptographic authentication implementation.
A caller able to instantiate arbitrary principals inside the process can still
forge identity; process/module access must therefore remain trusted.

## Permission separation

| Permission | Operation |
|---|---|
| `recovery:plan` | Prepare a bounded, read-only recovery plan |
| `recovery:approve` | Persist an exact, expiring, single-use approval |
| `recovery:execute` | Consume a persisted approval and hand off only its IDs |
| `recovery:revoke` | Revoke an active approval |

Approval and execution are separate permissions. The approval creator's identity
is taken from the authenticated principal; callers cannot supply an approver ID.
Revocation identity is derived the same way. Before orchestration, the approval store
appends a `recovery.execution_requested` event with the authenticated executor ID and
the exact approved intent IDs. This event records a request, not proof of successful
worker execution.

## Execution boundary

Execution delegates to the existing `RecoveryOrchestrator.execute_with_approval`.
That path checks the worker contract and capacity, consumes the durable approval,
revalidates the plan snapshot and candidate state, and delegates to the bounded
reconciliation worker. The worker remains responsible for fenced claims, runtime
identity correlation, evidence verification, and atomic budget settlement.

The service does not submit or resubmit Cayu tasks itself.

## Deliberate limitations

- No WSGI routes are added by this increment.
- The existing single bearer-token WSGI API is not a multi-user identity provider.
- No role or permission mapping is inferred from request JSON.
- No authentication tokens, passwords, or secrets are stored here.
- No production security claim is made until a trusted authenticator, permission
  mapping, deployment boundary, and integration tests are implemented.

## Validation

Run:

```bash
PYTHONPATH=src python -m unittest discover -s tests -p 'test_scc_recovery_service.py' -v
bash scripts/verify_f1.sh
```
