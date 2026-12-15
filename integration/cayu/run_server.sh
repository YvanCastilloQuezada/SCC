#!/usr/bin/env bash
ROOT="/home/arki/SCC"
CAYU_SOURCE_ROOT="${CAYU_SOURCE_ROOT:-/home/arki/SCC-F0-QUALIFICATION/cayu-0.27.0-5f3fc996a87376cbdae3e32df09d515582d8a3ea/checkout}"
if [ -d "$CAYU_SOURCE_ROOT/src/cayu" ]; then
    cd "$ROOT" || false
    PYTHONPATH="$ROOT:$CAYU_SOURCE_ROOT/src${PYTHONPATH:+:$PYTHONPATH}" python -m integration.cayu.server_bootstrap
else
    echo "CAYU_SOURCE_ROOT inválido: $CAYU_SOURCE_ROOT"
    echo "No se inició el servidor."
fi
