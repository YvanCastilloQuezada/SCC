#!/usr/bin/env bash
# SCC F0 — export the exact locally qualified Cayu environment.
# Read-only with respect to the virtualenv and upstream checkout.
# It writes evidence only under the qualification run's evidence directory.
# No shell set/exit commands are used.

RUN="${RUN:-/home/arki/SCC-F0-QUALIFICATION/cayu-0.27.0-5f3fc996a87376cbdae3e32df09d515582d8a3ea}"
PY="$RUN/env/bin/python"
CAYU="$RUN/env/bin/cayu"
CHECKOUT="$RUN/checkout"
WHEEL="$RUN/dist/cayu-0.27.0-py3-none-any.whl"

echo "============================================================"
echo "SCC F0 — CAYU ENVIRONMENT INVENTORY"
echo "============================================================"
echo "RUN=$RUN"

if [ ! -x "$PY" ]; then
  echo "BLOCKED: Python virtualenv not found: $PY"
else
  if [ ! -d "$CHECKOUT/.git" ]; then
    echo "BLOCKED: pinned source checkout not found: $CHECKOUT"
  else
    if [ ! -f "$WHEEL" ]; then
      echo "BLOCKED: qualified wheel not found: $WHEEL"
    else
      STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
      OUT="$RUN/evidence/environment-inventory-$STAMP"
      mkdir -p "$OUT"

      echo
      echo "===== 1. ENVIRONMENT METADATA ====="
      "$PY" --version > "$OUT/python-version.txt" 2>&1
      "$PY" -m pip --version > "$OUT/pip-version.txt" 2>&1
      "$CAYU" version --json > "$OUT/cayu-version.json" 2> "$OUT/cayu-version.stderr"
      git -C "$CHECKOUT" rev-parse HEAD > "$OUT/source-commit.txt" 2>&1
      git -C "$CHECKOUT" status --porcelain=v1 > "$OUT/source-status.txt" 2>&1
      sha256sum "$WHEEL" > "$OUT/wheel-sha256.txt" 2>&1

      echo
      echo "===== 2. INSTALLED DISTRIBUTIONS ====="
      "$PY" -m pip inspect --local > "$OUT/pip-inspect.json" 2> "$OUT/pip-inspect.stderr"
      INSPECT_STATUS=$?
      echo "PIP_INSPECT_STATUS=$INSPECT_STATUS"
      "$PY" -m pip list --format=json > "$OUT/pip-list.json" 2> "$OUT/pip-list.stderr"
      LIST_STATUS=$?
      echo "PIP_LIST_STATUS=$LIST_STATUS"
      "$PY" -m pip freeze --all > "$OUT/pip-freeze.txt" 2> "$OUT/pip-freeze.stderr"
      FREEZE_STATUS=$?
      echo "PIP_FREEZE_STATUS=$FREEZE_STATUS"

      echo
      echo "===== 3. DEPENDENCY CONSISTENCY ====="
      "$PY" -m pip check > "$OUT/pip-check.txt" 2>&1
      CHECK_STATUS=$?
      echo "PIP_CHECK_STATUS=$CHECK_STATUS"

      echo
      echo "===== 4. OUTPUT MANIFEST ====="
      (
        cd "$OUT" || pwd
        find . -maxdepth 1 -type f ! -name SHA256SUMS -print0 | sort -z | xargs -0 -r sha256sum
      ) > "$OUT/SHA256SUMS" 2>&1

      echo "INVENTORY_DIR=$OUT"
      echo "SOURCE_COMMIT=$(cat "$OUT/source-commit.txt" 2>/dev/null)"
      echo "WHEEL_SHA256=$(awk '{print $1}' "$OUT/wheel-sha256.txt" 2>/dev/null)"
      echo "PIP_INSPECT_STATUS=$INSPECT_STATUS"
      echo "PIP_LIST_STATUS=$LIST_STATUS"
      echo "PIP_FREEZE_STATUS=$FREEZE_STATUS"
      echo "PIP_CHECK_STATUS=$CHECK_STATUS"

      if [ "$INSPECT_STATUS" -eq 0 ] && [ "$LIST_STATUS" -eq 0 ] && [ "$FREEZE_STATUS" -eq 0 ] && [ "$CHECK_STATUS" -eq 0 ]; then
        echo "INVENTORY_EXPORT_STATUS=PASS"
      else
        echo "INVENTORY_EXPORT_STATUS=PARTIAL"
      fi
    fi
  fi
fi

echo
echo "SCC F0 inventory export finished. Review the files before attaching them to GitHub."
