#!/usr/bin/env bash
SCC_ROOT="/home/arki/SCC"
SCAFFOLD="/home/arki/SCC-CAYU-CODING-SCAFFOLD/scc-coding-probe"
PY="$SCAFFOLD/.venv-py314/bin/python"

if [ -x "$PY" ]; then
    echo "=== VERIFY ENV ==="
    "$PY" -c '
import sys, unicodedata
from importlib.metadata import version
import cayu
assert sys.version.startswith("3.14.4"), sys.version
assert unicodedata.unidata_version == "16.0.0", unicodedata.unidata_version
assert version("cayu") == "0.27.0", version("cayu")
print("ENV_OK: Python", sys.version.split()[0], "Unicode", unicodedata.unidata_version, "CAYU", version("cayu"))
'
    cd "$SCAFFOLD" && "$PY" -m pytest -q --tb=no 2>&1 | tail -1
fi
