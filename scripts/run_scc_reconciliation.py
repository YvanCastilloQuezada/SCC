#!/usr/bin/env python3
"""Run SCC's durable CAYU opportunity reconciler as a supervised process.

Required environment:
  SCC_DATABASE_PATH
  CAYU_SCC_READBACK_BASE_URL
  CAYU_SCC_DISPATCH_TOKEN

Optional:
  SCC_RECONCILIATION_INTERVAL_SECONDS (default 15)
  SCC_RECONCILIATION_BATCH_SIZE (default 20)
  SCC_RECONCILIATION_LEASE_SECONDS (default 60)
  CAYU_SCC_READBACK_TIMEOUT_SECONDS (default 15)
  CAYU_SCC_READBACK_ALLOW_HTTP_INTERNAL (default false)
"""
from __future__ import annotations

import logging
import os
import signal
import socket
import threading
from pathlib import Path

from scc_core.budget_ledger import BudgetLedger
from scc_core.execution_governance import ExecutionGovernanceStore
from scc_core.opportunity_reconciliation import (
    PersistedSnapshotResolver,
    SCCOpportunityReconciliationAdapter,
)
from scc_core.reconciliation_runner import SCCOpportunityReconciliationRunner
from scc_core.runtime import CayuOpportunityHTTPTransport


def _positive_int(name: str, default: int, maximum: int) -> int:
    raw = os.environ.get(name, str(default))
    try:
        value = int(raw)
    except ValueError:
        raise ValueError(f"{name} must be an integer") from None
    if not 1 <= value <= maximum:
        raise ValueError(f"{name} must be between 1 and {maximum}")
    return value


def main() -> None:
    logging.basicConfig(
        level=os.environ.get("SCC_RECONCILIATION_LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    database = os.environ.get("SCC_DATABASE_PATH", "").strip()
    base_url = os.environ.get("CAYU_SCC_READBACK_BASE_URL", "").strip()
    token = os.environ.get("CAYU_SCC_DISPATCH_TOKEN", "").strip()
    if not database or not base_url or not token:
        raise ValueError(
            "SCC_DATABASE_PATH, CAYU_SCC_READBACK_BASE_URL and "
            "CAYU_SCC_DISPATCH_TOKEN are required"
        )
    try:
        timeout = float(os.environ.get("CAYU_SCC_READBACK_TIMEOUT_SECONDS", "15"))
        interval = float(os.environ.get("SCC_RECONCILIATION_INTERVAL_SECONDS", "15"))
    except ValueError:
        raise ValueError("Readback timeout and reconciliation interval must be numeric") from None
    if timeout <= 0 or interval <= 0:
        raise ValueError("Readback timeout and reconciliation interval must be positive")

    database_path = Path(database).expanduser().resolve()
    if not database_path.is_file():
        raise FileNotFoundError(
            f"SCC_DATABASE_PATH does not exist as a file: {database_path}; "
            "refusing to initialize a separate governance database"
        )
    worker_id = f"scc-reconciler:{socket.gethostname()}:{os.getpid()}"
    governance = ExecutionGovernanceStore(database_path)
    budget = BudgetLedger(database_path)
    runtime = CayuOpportunityHTTPTransport(
        base_url=base_url,
        bearer_token=token,
        timeout_seconds=timeout,
        allow_insecure_internal_http=(
            os.environ.get("CAYU_SCC_READBACK_ALLOW_HTTP_INTERNAL", "").strip().lower()
            == "true"
        ),
    )
    lease_seconds = _positive_int("SCC_RECONCILIATION_LEASE_SECONDS", 60, 3600)
    if lease_seconds <= timeout + 10:
        raise ValueError("SCC_RECONCILIATION_LEASE_SECONDS must exceed CAYU_SCC_READBACK_TIMEOUT_SECONDS by at least 10 seconds")
    adapter = SCCOpportunityReconciliationAdapter(
        runtime=runtime,
        governance=governance,
        budget=budget,
        worker_id=worker_id,
        lease_seconds=lease_seconds,
        snapshot_resolver=PersistedSnapshotResolver(database_path),
    )
    runner = SCCOpportunityReconciliationRunner(
        governance=governance,
        adapter=adapter,
        batch_size=_positive_int("SCC_RECONCILIATION_BATCH_SIZE", 20, 500),
    )

    stopped = threading.Event()
    signal.signal(signal.SIGTERM, lambda _signum, _frame: stopped.set())
    signal.signal(signal.SIGINT, lambda _signum, _frame: stopped.set())
    logging.getLogger(__name__).info("Starting SCC reconciliation worker %s", worker_id)
    runner.run_forever(
        interval_seconds=interval,
        stop_requested=stopped.is_set,
        sleep=stopped.wait,
    )
    logging.getLogger(__name__).info("Stopped SCC reconciliation worker %s", worker_id)


if __name__ == "__main__":
    main()
