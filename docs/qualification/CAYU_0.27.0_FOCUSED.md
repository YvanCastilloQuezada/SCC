# Cayu 0.27.0 — F0 focused qualification

## Decision status

**Focused qualification: PASS. Runtime adoption: NOT DECIDED.**

This report records the local qualification evidence supplied from the SCC evaluation environment. It does not claim that Cayu has been integrated into SCC, that a production runtime has been selected, or that the full upstream CI/release profile has passed.

## Pinned source and artifact

| Item | Value |
|---|---|
| Project | Cayu |
| Version | 0.27.0 |
| Source commit | `5f3fc996a87376cbdae3e32df09d515582d8a3ea` |
| Qualification environment | `/home/arki/SCC-F0-QUALIFICATION/cayu-0.27.0-5f3fc996a87376cbdae3e32df09d515582d8a3ea` |
| Python | 3.12.15 |
| Wheel | `cayu-0.27.0-py3-none-any.whl` |
| Wheel SHA-256 | `ced4ff7529ce6e41424ad41f4e1450554af5772d84a3d1d3af4d1ced15825be2` |
| Checkout state | Clean at the pinned commit |
| Import identity | PASS |

The build provenance reported origin `WHEEL_RECORD`, availability `AVAILABLE`, strength `STRUCTURAL`, fingerprint `b2753ce59f500016b88cb90abfac15b51247554618adfaf56e6465b21c122685`, artifact kind `WHEEL`, and artifact digest `95d4a4068f68df05f923544f0c2bbf8016c1ecd24ed2fc535622dff4c13ae434`. The provenance record did **not** populate `source_revision`; therefore the source-to-wheel association is supported by the pinned clean checkout and recorded artifact hashes, but is not independently asserted by that provenance field.

## Executed qualification

### 1. Runtime Acceptance

- Result: **PASS**
- Report status: `passed`
- Score: `1.0`
- Cases: 7 passed
- Execution mode: hermetic
- Network: disabled
- Provider credentials: not used
- LLM judge: not used

The seven cases exercised tool execution, workspace behavior, context observability, knowledge-tool roundtrip, subagent roundtrip, usage accounting, and budget interruption. These are runtime-contract checks; they do not establish live-provider compatibility or model quality.

### 2. Order Support example

- Result: **PASS**
- Pytest: **4 passed**
- Failures/errors/skips: 0
- Guide generation: exit code 0
- Example CLI help: exit code 0

The first attempt was blocked by incomplete staging of the upstream example test support files. The retry staged `tests/`, `pyproject.toml`, and `scripts/` into an isolated evidence directory and completed successfully. This was a qualification-harness correction, not an upstream source modification.

### 3. Fresh Process focused qualification

- Result: **PASS**
- Report status: `passed`
- Exit code: 0
- Scope: `focused`
- Database: SQLite
- Repetitions: 1
- Case IDs: 19, with setup/call/teardown phases passing
- Subprocesses started: 33
- Remaining subprocesses/process groups after completion: 0
- Duration: approximately 279.559 seconds

The focused run exercised process termination/recovery boundaries, including model dispatch, tool effect, approval, task claim, attachment, and the pending-approval terminal-publication invariant.

## Explicit limitations

The following have **not** been established by this qualification:

1. Full default release profile.
2. Full upstream CI matrix (including all 12 shards and external service requirements).
3. Live-provider execution, network-enabled operation, or credential handling.
4. Production sandbox isolation across filesystem, process, CPU, memory, time, network, and secrets.
5. Multi-worker or distributed operation.
6. Production cost accounting against an operational price book. The run reported `no_price_book`.
7. Repeated stress/reliability qualification beyond the single focused repetition.
8. SCC adapter implementation or end-to-end SCC integration.

## F0 conclusion

Cayu 0.27.0 has passed the documented **focused local runtime qualification**. This is sufficient to justify proceeding to a controlled SCC adapter prototype, subject to the remaining F0 checks and security review. It is **not** sufficient to declare Cayu the final or production runtime.

The SCC runtime boundary must remain provider-neutral. Cayu must remain behind an SCC-owned adapter, and SCC must retain authority over project state, task lifecycle, permissions, approvals, memory, recovery policy, and evidence.

## Evidence provenance

The results above are transcribed from the qualification command output and reports supplied from the local evaluation environment. The evidence directory is recorded as:

`/home/arki/SCC-F0-QUALIFICATION/cayu-0.27.0-5f3fc996a87376cbdae3e32df09d515582d8a3ea/evidence`

The local evidence files themselves are not embedded in this repository commit. A future evidence-ingestion step should attach immutable report artifacts or their cryptographic hashes before treating this report as a complete reproducibility package.
