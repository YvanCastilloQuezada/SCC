#!/usr/bin/env bash
# LEGACY: early CAYU 0.27.0 in-process/HTTP integration.
# Do not use for CAYU 0.28.0; run the worker from the SCC-CAYU repository.
ROOT="/home/arki/SCC"
ENV_FILE="$ROOT/integration/cayu/.env"
if [ ! -f "$ENV_FILE" ]; then
    echo "ERROR: falta $ENV_FILE"
else
    source "$ENV_FILE"
    export SCC_ROOT CAYU_DATA_DIR CAYU_DB_PATH CAYU_BASE_URL
    export CAYU_MODEL_BASE_URL CAYU_MODEL_NAME CAYU_MODEL_API_KEY
    export CAYU_MODEL_ALLOW_HTTP CAYU_MODEL_TIMEOUT_SECONDS
    export CAYU_AGENT_NAME CAYU_SCC_TASK_TYPE CAYU_AUTH_MODE
    export CAYU_SERVER_USERNAME CAYU_SERVER_PASSWORD
    export CAYU_HOST CAYU_PORT CAYU_SERVER_DEPLOYMENT_NAME
    export CAYU_WORKER_ID CAYU_WORKER_CONCURRENCY
    export CAYU_WORKER_LEASE_SECONDS CAYU_WORKER_POLL_SECONDS
    export CAYU_SOURCE_ROOT CAYU_IPC_SOCKET
    if [ -d "$CAYU_SOURCE_ROOT/src/cayu" ]; then
        cd "$ROOT" || echo "ERROR: no se pudo acceder a SCC"
        PYTHONPATH="$ROOT/src:$ROOT:$CAYU_SOURCE_ROOT/src${PYTHONPATH:+:$PYTHONPATH}" \
            "$ROOT/.venv-cayu/bin/python" -m integration.cayu.worker_bootstrap
    else
        echo "ERROR: checkout Cayu inválido: $CAYU_SOURCE_ROOT"
    fi
fi
