# SCC / CAYU — Setup y Operación

## Entorno

- Python: 3.14.4 (Unicode 16.0.0, compatible con SQLite FTS de CAYU)
- CAYU: 0.27.0
- Scaffold: /home/arki/SCC-CAYU-CODING-SCAFFOLD/scc-coding-probe
- Venv: .venv-py314

## Arrancar servicios

### 1. llama-server 12B Coder (puerto 11800)

nohup /home/arki/ARE-AI-MODEL-LAB/runtime/llama.cpp-b12971/llama-b12971/llama-server --model /home/arki/ARE-AI-MODEL-LAB-C5.1-GIT/models/gemma4-v2-Q4_K_M.gguf --host 127.0.0.1 --port 11800 --ctx-size 98304 --parallel 1 --no-kv-offload --n-gpu-layers 99 --device CUDA0 --flash-attn on --jinja --temp 0 --top-p 0.95 --top-k 64 > /tmp/llama-v2-11800.log 2>&1 &

### 2. llama-server E2B IT (puerto 11801)

nohup /home/arki/ARE-AI-MODEL-LAB/runtime/llama.cpp-b12971/llama-b12971/llama-server --model /home/arki/ARE-AI-MODEL-LAB-C5.1-GIT/models/google_gemma-4-E2B-it-Q4_K_S.gguf --host 127.0.0.1 --port 11801 --ctx-size 98304 --parallel 1 --no-kv-offload --n-gpu-layers 20 --device CUDA1 --flash-attn on --jinja --temp 0 --top-p 0.95 --top-k 64 > /tmp/llama-e2b-11801.log 2>&1 &

### 3. Registry API (puerto 11802)

cd /home/arki/SCC/src
nohup /home/arki/SCC-CAYU-CODING-SCAFFOLD/scc-coding-probe/.venv-py314/bin/python -m uvicorn scc_core.model_registry_api:build_default_app --factory --host 127.0.0.1 --port 11802 > /tmp/scc-registry-api.log 2>&1 &

## Verificar servicios

curl http://127.0.0.1:11800/v1/models
curl http://127.0.0.1:11801/v1/models
curl http://127.0.0.1:11802/registry/health
curl http://127.0.0.1:11802/registry/models

## Verificación de regresión

cd /home/arki/SCC-CAYU-CODING-SCAFFOLD/scc-coding-probe
.venv-py314/bin/python -m pytest -q
uv lock --check

## Notas importantes

- No usar set -e ni exit en scripts de automatización (cierra la ventana).
- Usar nohup + & para servicios que deben sobrevivir a la terminal.
- Variables de entorno: la configuración dual tiene default local; no requiere export manual.
- Fallback: si el Registry API cae, CAYU usa configured_agent_model(role).
- v2 del 12B: la v1 no ejecuta tool_calls multi-paso; v2 sí.
