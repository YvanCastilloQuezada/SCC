#!/usr/bin/env bash

ROOT="/home/arki/SCC"
CAYU="/home/arki/SCC-F0-QUALIFICATION/cayu-0.27.0-5f3fc996a87376cbdae3e32df09d515582d8a3ea/checkout"
VENV="$ROOT/.venv-cayu"
EXPECTED_COMMIT="5f3fc996a87376cbdae3e32df09d515582d8a3ea"

echo "============================================================"
echo "SCC — CAYU 0.27.0 ENVIRONMENT"
echo "============================================================"

cd "$ROOT" || echo "ERROR: ROOT NO DISPONIBLE"

if [ ! -f "$CAYU/pyproject.toml" ]; then
    echo "ERROR: NO SE ENCONTRO EL PYPROJECT DE CAYU"
else

    ACTUAL_COMMIT="$(git -C "$CAYU" rev-parse HEAD 2>/dev/null)"

    if [ "$ACTUAL_COMMIT" != "$EXPECTED_COMMIT" ]; then
        echo "ERROR: COMMIT CAYU NO COINCIDE"
        echo "EXPECTED=$EXPECTED_COMMIT"
        echo "ACTUAL=$ACTUAL_COMMIT"
    else

        CAYU_STATUS_BEFORE="$(git -C "$CAYU" status --porcelain)"

        echo
        echo "===== 1. CREAR ENTORNO AISLADO ====="

        if [ ! -x "$VENV/bin/python" ]; then
            python -m venv "$VENV"
        fi

        if [ -x "$VENV/bin/python" ]; then

            echo
            echo "===== 2. INSTALAR SCC/CAYU SERVER ====="

            "$VENV/bin/python" -m pip install \
                "$CAYU[server]" \
                "pytest>=8"

            INSTALL_STATUS=$?

            if [ "$INSTALL_STATUS" -eq 0 ]; then

                echo
                echo "===== 3. VERIFICAR DEPENDENCIAS ====="

                "$VENV/bin/python" - <<'PY'
import importlib.metadata as md

packages = [
    "cayu",
    "pydantic",
    "fastapi",
    "uvicorn",
    "sse-starlette",
    "httpx",
    "pytest",
]

for package in packages:
    try:
        print(f"{package}: {md.version(package)}")
    except md.PackageNotFoundError:
        print(f"{package}: MISSING")
PY

                echo
                echo "===== 4. VERIFICAR IMPORTACION CAYU ====="

                "$VENV/bin/python" - <<'PY'
from cayu import AgentSpec, CayuApp
from cayu.tasks.types import TaskTypeSpec

print("AgentSpec: OK")
print("CayuApp: OK")
print("TaskTypeSpec: OK")
PY

                IMPORT_STATUS=$?

                if [ "$IMPORT_STATUS" -eq 0 ]; then

                    echo
                    echo "===== 5. PRUEBAS COMPLETAS SCC ====="

                    PYTHONPATH="$ROOT/src:$CAYU/src" \
                        "$VENV/bin/python" -m pytest \
                        -q --disable-warnings

                    PYTEST_STATUS=$?

                    echo
                    echo "===== 6. INTEGRIDAD GIT CAYU ====="

                    CAYU_STATUS_AFTER="$(git -C "$CAYU" status --porcelain)"

                    if [ "$CAYU_STATUS_BEFORE" = "$CAYU_STATUS_AFTER" ]; then
                        echo "CAYU_SOURCE_STATUS=UNCHANGED"
                    else
                        echo "CAYU_SOURCE_STATUS=CHANGED"
                        echo "REVISAR CAMBIOS EN CHECKOUT CAYU"
                    fi

                    echo
                    echo "===== 7. VALIDACION SCC ====="

                    git diff --check
                    DIFF_STATUS=$?

                    echo
                    echo "===== RESULTADO ====="
                    echo "INSTALL_STATUS=$INSTALL_STATUS"
                    echo "IMPORT_STATUS=$IMPORT_STATUS"
                    echo "PYTEST_STATUS=$PYTEST_STATUS"
                    echo "DIFF_STATUS=$DIFF_STATUS"
                    echo "CAYU_SERVER_STARTED=NO"
                    echo "CAYU_WORKER_STARTED=NO"
                    echo "SCC_EXECUTION_ENABLED=NO"

                else
                    echo "ERROR: IMPORTACION CAYU FALLIDA"
                fi

            else
                echo "ERROR: INSTALACION DE DEPENDENCIAS FALLIDA"
            fi

        else
            echo "ERROR: NO SE PUDO CREAR EL ENTORNO VIRTUAL"
        fi
    fi
fi

echo
echo "SCC_CAYU_ENVIRONMENT_FINISHED"
