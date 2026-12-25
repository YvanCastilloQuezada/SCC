# SCC Opportunity Reconciliation Worker

## Purpose

Run the SCC-owned periodic readback and settlement loop as a separately
supervised process. It does not execute tasks and does not replace CAYU's
TaskStore, workers, or ArtifactStore. It polls SCC's durable dispatch-intent
records and delegates every eligible item to
`SCCOpportunityReconciliationAdapter`.

Run one or more instances only when they share the same SCC database and CAYU
readback endpoint. SQLite claims and fencing tokens coordinate competing
instances; use a persistent database on storage that supports SQLite locking.
Do not place the database on an unreliable network filesystem.

## Required configuration

Set these variables in the process environment or a protected environment file:

- `SCC_DATABASE_PATH`: exact SQLite database path used by the running SCC API.
  Do not create a second database for the worker.
- `CAYU_SCC_READBACK_BASE_URL`: CAYU internal application base URL ending in
  `/app`, as required by the SCC-CAYU readback routes.
- `CAYU_SCC_DISPATCH_TOKEN`: same machine credential configured for the
  authenticated CAYU readback endpoints.

Optional settings:

- `SCC_RECONCILIATION_INTERVAL_SECONDS`: polling interval; default 15.
- `SCC_RECONCILIATION_BATCH_SIZE`: maximum candidate count per pass; default 20.
- `SCC_RECONCILIATION_LEASE_SECONDS`: reconciliation claim lease; default 60. It must exceed the CAYU readback HTTP timeout by at least 10 seconds. The lease is renewed under the same fencing token immediately before artifact readback; expired leases cannot be revived.
- `CAYU_SCC_READBACK_TIMEOUT_SECONDS`: HTTP timeout; default 15.
- `CAYU_SCC_READBACK_ALLOW_HTTP_INTERNAL`: set to `true` only for a trusted
  internal network; otherwise use HTTPS or loopback HTTP.
- `SCC_RECONCILIATION_LOG_LEVEL`: default INFO.

Never commit credentials or put the bearer token in command-line arguments.

## Run

From the SCC repository root, using the same Python environment as SCC:

```bash
PYTHONPATH=src python scripts/run_scc_reconciliation.py
```

Run it under the host's process supervisor (for example systemd or a container
restart policy). The process handles SIGTERM/SIGINT and exits cleanly. The
supervisor should restart it after an unexpected process failure.

## Safety and behavior

- The candidate query is bounded and deterministic.
- Submission recovery states without a persisted CAYU task identity are skipped;
  this process never resubmits an ambiguous task.
- The adapter obtains the authoritative reconciliation lease and fencing token for both `SUBMITTED` and `UNKNOWN` intents that already have a persisted CAYU task identity.
- A nonterminal CAYU task is deferred; its claim expires before another attempt.
- A terminal success is settled only after SCC verifies the authorization,
  five-session measured usage, dossier structure, artifact metadata and bytes.
- Failed/cancelled executions or unverifiable evidence remain held as UNKNOWN
  for governed exception handling; they are not silently settled as zero.
- One candidate failure is logged and does not prevent later candidates from
  being processed.
- The worker does not expose a new public HTTP endpoint.

## Operational acceptance still required

Unit tests and CI do not prove the worker is running against the production
SQLite database or that CAYU readback credentials are correct. Before enabling
it as an unattended service, verify on the target host:

1. The API and worker use the identical `SCC_DATABASE_PATH`.
2. The worker can reach the CAYU readback endpoint using the machine credential.
3. A real submitted CAYU task is observed as nonterminal, then later reconciled.
4. Duplicate worker instances cannot settle the same intent twice.
5. Restarting the worker during readback does not bypass lease/fencing checks.
6. A readback whose artifact fetch approaches the lease boundary renews the same live claim; an expired or superseded claim is rejected.\n7. The resulting budget reservation and dispatch intent are both terminal and
   the evidence digest is persisted.

GPU inference qualification remains a separate acceptance activity.
