# SCC–Cayu 0.27.0 integration runbook

## Ownership and process boundary

SCC remains the sole authority for project scope, actor authorization, policy,
budgets, dispatch, verification and acceptance. Cayu is a subordinate task
runtime. Its API server and task worker are separate processes. Task creation
does not start a worker.

All SCC integration source and deployment entrypoints live under
`/home/arki/SCC`. The qualified Cayu checkout is read-only and is added to
`PYTHONPATH` only when starting a process. The default durable database is
`/home/arki/SCC/var/cayu/cayu.sqlite3`; both Cayu processes must use that exact
file.

## Configuration

Copy `.env.example` values into the environment used by the Cayu API, Cayu
worker and SCC service. Do not commit secrets. Required model settings are:

- `CAYU_MODEL_BASE_URL`: OpenAI-compatible local inference endpoint.
- `CAYU_MODEL_NAME`: exact model identifier accepted by that endpoint.
- `CAYU_MODEL_API_KEY`: provider credential; local servers may use a dummy
  value if the endpoint does not enforce API keys.

The model URL and model identifier are deliberately not guessed. Set them to
the actual active inference server. The factory uses `ChatCompletionsProvider`
and allows HTTP only when `CAYU_MODEL_ALLOW_HTTP=true`.

Cayu server authentication supports two modes in the SCC HTTP transport:

- `CAYU_AUTH_MODE=basic` (default): `CAYU_SERVER_USERNAME` and
  `CAYU_SERVER_PASSWORD`, matching Cayu's official `BasicAuth` server setup.
- `CAYU_AUTH_MODE=bearer`: `CAYU_OPERATOR_TOKEN`, for a Cayu deployment whose
  configured authentication dependency actually accepts Bearer tokens.

Do not set both modes. BasicAuth is the default deployment path here; Bearer
must not be assumed to work with Cayu's BasicAuth example.

## Start commands — explicit operator action only

Prerequisites: install the qualified Cayu 0.27.0 checkout and its server extra
in the Python environment used by SCC. The server extra supplies optional
server dependencies such as `sse-starlette`; the current environment check
showed that this dependency is not installed. From the intended Python
environment, run this once after confirming the environment:

```bash
CAYU_SOURCE_ROOT=/home/arki/SCC-F0-QUALIFICATION/cayu-0.27.0-5f3fc996a87376cbdae3e32df09d515582d8a3ea/checkout
python -m pip install -e "${CAYU_SOURCE_ROOT}[server]"
```

No dependency installation is performed by the SCC scripts.

Start the API in one terminal, only when approved:

```bash
cd /home/arki/SCC
bash integration/cayu/run_server.sh
```

Start the worker in a second terminal, only when approved:

```bash
cd /home/arki/SCC
bash integration/cayu/run_worker.sh
```

The worker is independently supervised. Its default concurrency is one and
its task query is restricted to `scc.execute`. It shares the same SQLite task
store as the API process. Do not run multiple workers against this SQLite
store unless the deployment has been explicitly qualified for that topology.

## SCC connection

Set the SCC process environment:

```text
CAYU_BASE_URL=http://127.0.0.1:8000
CAYU_AUTH_MODE=basic
CAYU_SERVER_USERNAME=scc-service
CAYU_SERVER_PASSWORD=<same secret used by Cayu>
CAYU_SCC_TASK_TYPE=scc.execute
```

Construct `build_cayu_scc_integration(...)` with a real execution policy and
keep `execution_enabled=False` until the end-to-end qualification is complete.
The API dispatch endpoint also requires a trusted `principal_resolver`, the
`execution:dispatch` permission and a published plan containing a READY task.

## Verification gate

1. Confirm the API health endpoint is reachable.
2. Confirm `/api/task-types` returns exactly the registered `scc.execute` type.
3. Confirm a task submitted through SCC appears in Cayu with the same operation
   identity and is claimed by the separately started worker.
4. Confirm Cayu's terminal result is retrieved by SCC reconciliation.
5. Confirm SCC's evidence verifier independently accepts or rejects the
   deliverable. Cayu `completed` is not SCC acceptance.

No production-ready claim is permitted until this complete path is exercised
against the actual local model endpoint, persistent database and SCC policy.
