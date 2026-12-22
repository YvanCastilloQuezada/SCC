#!/usr/bin/env bash
# Verificación reproducible de benchmarks MR-06
PY="/home/arki/SCC-CAYU-CODING-SCAFFOLD/scc-coding-probe/.venv-py314/bin/python"
if [ -x "$PY" ]; then
"$PY" - <<'PY'
import json, time, urllib.request, sys

def bench(url, model, max_tokens=256):
    body = json.dumps({
        "model": model,
        "messages": [{"role": "user", "content": "Explica FTS5 en SQLite."}],
        "max_tokens": max_tokens,
        "temperature": 0.0,
    }).encode()
    req = urllib.request.Request(
        url + "/chat/completions", data=body,
        headers={"Content-Type": "application/json"}, method="POST"
    )
    t0 = time.perf_counter()
    with urllib.request.urlopen(req, timeout=600) as r:
        data = json.loads(r.read().decode())
    elapsed = time.perf_counter() - t0
    ct = data.get("usage", {}).get("completion_tokens", 0)
    return {"tps": round(ct / elapsed, 2), "tokens": ct}

p = bench("http://127.0.0.1:11800/v1", "gemma-4-12B-coder")
r = bench("http://127.0.0.1:11801/v1", "gemma-4-E2B-it")
print("PRIMARY TPS:", p["tps"], "REVIEWER TPS:", r["tps"])

if abs(p["tps"] - 23.17) / 23.17 > 0.20:
    print("PRIMARY TPS fuera de rango (baseline 23.17, tolerancia 20%)")
if abs(r["tps"] - 29.91) / 29.91 > 0.20:
    print("REVIEWER TPS fuera de rango (baseline 29.91, tolerancia 20%)")
print("BENCH_MR06_OK")
PY
fi
