#!/usr/bin/env bash
# Phase D E2E orchestrator v7. No set -e, no exit.

SCC_DIR="/home/arki/SCC-INTEGRATION-20261219"
CAYU_DIR="/home/arki/SCC-CAYU-INTEGRATION-20261219"
PHASE_D="/tmp/scc-phase-d"

# --- Limpieza previa ---
pkill -9 -f "run_scc_server" 2>/dev/null
pkill -9 -f "run_cayu_http_server" 2>/dev/null
pkill -9 -f "cayu serve" 2>/dev/null
pkill -9 -f "uvicorn" 2>/dev/null
pkill -9 -f "operations.opportunity_worker" 2>/dev/null
sleep 2

rm -rf "$PHASE_D"
mkdir -p "$PHASE_D"

export SCC_BEARER_TOKEN="phase-d-scc-bearer-$(date +%s)"
export SCC_DB_PATH="$PHASE_D/scc.sqlite3"
export SCC_HOST="127.0.0.1"
export SCC_PORT="8080"
export SCC_URL="http://127.0.0.1:8080"

export SCC_API_BASE_URL="$SCC_URL"
export SCC_API_BEARER_TOKEN="$SCC_BEARER_TOKEN"
export SCC_API_TIMEOUT_SECONDS="15"
export SCC_API_ALLOW_INTERNAL_HTTP="true"

export CAYU_SCC_DISPATCH_TOKEN="phase-d-cayu-dispatch-$(date +%s)"
export CAYU_SCC_DISPATCH_URL="http://127.0.0.1:8000/app/internal/scc/opportunity-evaluations"
export CAYU_SCC_DISPATCH_ALLOW_HTTP_INTERNAL="true"
export CAYU_SCC_DISPATCH_TIMEOUT_SECONDS="60"
export CAYU_URL="http://127.0.0.1:8000"

export SCC_OPC_GPU3060_BASE_URL="http://127.0.0.1:11810"
export SCC_OPC_GPU3060_MODEL="/home/arki/ARE-AI-MODEL-LAB-C5.1-GIT/models/GEMMA-Q6/GEMMA-12B-AGENTIC-V2-Q6/gemma4-v2-Q6_K.gguf"
export SCC_OPC_GPU_A400_BASE_URL="http://127.0.0.1:11811"
export SCC_OPC_GPU_A400_MODEL="/home/arki/ARE-AI-MODEL-LAB-C5.1-GIT/models/GEMMA-Q6/GEMMA-E2B-Q6/google_gemma-4-E2B-it-Q6_K.gguf"

export CAYU_MEMORY_EVIDENCE_KEY="phase-d-memory-evidence-key-must-be-32-bytes-long-$(date +%s)"
export PYTHONPATH="$SCC_DIR/src:$CAYU_DIR/packages/opc_agents/src:$CAYU_DIR/cayu-app:$PYTHONPATH"

SCC_PID=""
CAYU_PID=""
WORKER_PID=""

cleanup() {
  echo "cleanup..."
  for PID in "$WORKER_PID" "$CAYU_PID" "$SCC_PID"; do
    if [ -n "$PID" ]; then
      pkill -9 -P "$PID" 2>/dev/null
      kill -9 "$PID" 2>/dev/null
    fi
  done
  sleep 1
}
trap cleanup EXIT

echo "--- Arrancando SCC ---"
cd "$SCC_DIR"
"$SCC_DIR/.venv/bin/python" "$SCC_DIR/scripts/run_scc_server.py" \
  > "$PHASE_D/scc.log" 2>&1 &
SCC_PID=$!
sleep 2
head -5 "$PHASE_D/scc.log"

echo "--- Esperando SCC /health ---"
for i in $(seq 1 20); do
  if curl -sS -o /dev/null -w "%{http_code}" \
     -H "Authorization: Bearer $SCC_BEARER_TOKEN" \
     "http://127.0.0.1:8080/health" 2>/dev/null | grep -q "^200$"; then
    echo "SCC /health OK"
    break
  fi
  sleep 0.5
done

echo "--- Arrancando CAYU HTTP server v2 ---"
cd "$CAYU_DIR/cayu-app"
"$CAYU_DIR/cayu-app/.venv/bin/python" "$CAYU_DIR/cayu-app/scripts/run_cayu_http_server.py" \
  > "$PHASE_D/cayu.log" 2>&1 &
CAYU_PID=$!
echo "CAYU_PID=$CAYU_PID"

echo "--- Esperando CAYU /debug/health (verificar que es NUESTRO servidor) ---"
CAYU_READY=0
for i in $(seq 1 40); do
  RESP=$(curl -sS http://127.0.0.1:8000/debug/health 2>/dev/null)
  if echo "$RESP" | grep -q '"server":"run_cayu_http_server_v2"'; then
    echo "CAYU server OK: $RESP"
    CAYU_READY=1
    break
  fi
  sleep 0.5
done
if [ "$CAYU_READY" != "1" ]; then
  echo "FATAL: CAYU server no arrancó. cayu.log:"
  cat "$PHASE_D/cayu.log" 2>/dev/null | head -40
fi

echo "--- Verificar /app/agent (debe ser 404, no HTML) ---"
curl -sS -i http://127.0.0.1:8000/app/agent 2>&1 | head -6

echo "--- Verificar /app/internal/scc/opportunity-evaluations SIN auth (debe ser 401) ---"
curl -sS -i -X POST http://127.0.0.1:8000/app/internal/scc/opportunity-evaluations \
  -H "Content-Type: application/json" -d '{}' 2>&1 | head -6

echo "--- Verificar /app/internal/scc/opportunity-evaluations con bearer correcto body {} (debe ser 422) ---"
curl -sS -i -X POST http://127.0.0.1:8000/app/internal/scc/opportunity-evaluations \
  -H "Authorization: Bearer $CAYU_SCC_DISPATCH_TOKEN" \
  -H "Content-Type: application/json" -d '{}' 2>&1 | head -6

echo "--- Arrancando cayu-opportunity-worker ---"
cd "$CAYU_DIR/cayu-app"
"$CAYU_DIR/cayu-app/.venv/bin/python" -m operations.opportunity_worker \
  > "$PHASE_D/worker.log" 2>&1 &
WORKER_PID=$!
echo "WORKER_PID=$WORKER_PID"
sleep 2
head -10 "$PHASE_D/worker.log"

echo
echo "============================================================"
echo "== EJECUTANDO E2E CLIENT"
echo "============================================================"
cd "$SCC_DIR"
"$SCC_DIR/.venv/bin/python" "$SCC_DIR/scripts/phase_d_e2e_client.py"
E2E_EXIT=$?

echo
echo "============================================================"
echo "== RESULTADOS (E2E_EXIT=$E2E_EXIT)"
echo "============================================================"
echo "--- SCC log (tail 40) ---"
tail -40 "$PHASE_D/scc.log" 2>/dev/null
echo "--- CAYU log (tail 40) ---"
tail -40 "$PHASE_D/cayu.log" 2>/dev/null
echo "--- worker log (tail 80) ---"
tail -80 "$PHASE_D/worker.log" 2>/dev/null
echo "FIN (PID SCC=$SCC_PID CAYU=$CAYU_PID WORKER=$WORKER_PID)"
