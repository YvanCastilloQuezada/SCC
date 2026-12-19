#!/usr/bin/env bash

VALIDATION_FAILED=0

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

if [ -x "$ROOT/.venv-cayu/bin/python" ]; then
    PYTHON="$ROOT/.venv-cayu/bin/python"
elif [ -n "${VIRTUAL_ENV:-}" ] && [ -x "$VIRTUAL_ENV/bin/python" ]; then
    PYTHON="$VIRTUAL_ENV/bin/python"
else
    PYTHON="python3"
fi

PYTHONPATH_PARTS=("$ROOT/src" "$ROOT")

for cayu_src in "$ROOT"/vendor/cayu/*/src; do
    if [ -d "$cayu_src/cayu" ]; then
        PYTHONPATH_PARTS+=("$cayu_src")
    fi
done

for checkout in "$ROOT"/../SCC-F0-QUALIFICATION/cayu-*/checkout; do
    if [ -d "$checkout/src/cayu" ]; then
        PYTHONPATH_PARTS+=("$checkout/src")
    elif [ -d "$checkout/cayu" ]; then
        PYTHONPATH_PARTS+=("$checkout")
    fi
done

export PYTHONPATH="$(IFS=:; echo "${PYTHONPATH_PARTS[*]}")"

printf '%s\n' "ROOT=$ROOT"
printf '%s\n' "PYTHON=$PYTHON"
printf '%s\n' "PYTHONPATH=$PYTHONPATH"

"$PYTHON" --version

if "$PYTHON" -c "import scc_core; import cayu; print('SCC_IMPORT=', scc_core.__file__); print('CAYU_IMPORT=', cayu.__file__)"; then
    echo "ENV_IMPORT_STATUS=PASS"
else
    echo "ENV_IMPORT_STATUS=FAIL"
    VALIDATION_FAILED=1
fi

if "$PYTHON" -m compileall -q "$ROOT/src" "$ROOT/tests"; then
    echo "COMPILE_STATUS=PASS"
else
    echo "COMPILE_STATUS=FAIL"
    VALIDATION_FAILED=1
fi

if "$PYTHON" -m unittest discover -s "$ROOT/tests" -v; then
    echo "UNIT_TEST_STATUS=PASS"
else
    echo "UNIT_TEST_STATUS=FAIL"
    VALIDATION_FAILED=1
fi

if [ "$VALIDATION_FAILED" -eq 0 ]; then
    echo "OVERALL_STATUS=PASS"
else
    echo "OVERALL_STATUS=FAIL"
    false
fi
