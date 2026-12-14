#!/usr/bin/env bash

printf '%s\n' "============================================================"
printf '%s\n' "SCC F1 — LOCAL STATIC + UNIT VALIDATION"
printf '%s\n' "============================================================"
printf '\n%s\n' "===== PYTHON ====="
python3 --version

printf '\n%s\n' "===== COMPILE ====="
if python3 -m compileall -q src tests; then
    printf '%s\n' "COMPILE_STATUS=PASS"
else
    printf '%s\n' "COMPILE_STATUS=FAIL"
    false
fi

printf '\n%s\n' "===== UNIT TESTS ====="
if PYTHONPATH=src python3 -m unittest discover -s tests -v; then
    printf '%s\n' "UNIT_TEST_STATUS=PASS"
else
    printf '%s\n' "UNIT_TEST_STATUS=FAIL"
    false
fi

printf '\n%s\n' "SCC F1 LOCAL VALIDATION FINISHED"
