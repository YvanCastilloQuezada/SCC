"""Dedicated Cayu worker process for SCC-dispatched tasks."""
from __future__ import annotations

import asyncio
import os
import signal

from cayu.tasks import TaskQuery
from cayu.tasks.worker import run_task_worker

from integration.cayu.cayu_app_factory import build_cayu_app
from integration.cayu.scc_task_worker import handle_scc_task


async def _run() -> int:
    app, task_store = build_cayu_app()
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:
            pass

    worker_id = os.environ.get("CAYU_WORKER_ID", "scc-cayu-worker-01")
    task_type = os.environ.get("CAYU_SCC_TASK_TYPE", "scc.execute")
    concurrency = int(os.environ.get("CAYU_WORKER_CONCURRENCY", "1"))
    lease_seconds = int(os.environ.get("CAYU_WORKER_LEASE_SECONDS", "300"))
    if concurrency < 1 or lease_seconds < 30:
        raise RuntimeError("Worker concurrency must be positive and lease must be >= 30 seconds")

    return await run_task_worker(
        app,
        task_store,
        handle_scc_task,
        worker_id=worker_id,
        query=TaskQuery(type=task_type),
        concurrency=concurrency,
        lease_seconds=lease_seconds,
        poll_interval_s=float(os.environ.get("CAYU_WORKER_POLL_SECONDS", "1.0")),
        stop=stop,
    )


def main() -> None:
    handled = asyncio.run(_run())
    print(f"SCC_CAYU_WORKER_HANDLED={handled}")


if __name__ == "__main__":
    main()
