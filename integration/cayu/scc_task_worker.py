"""SCC task handler for a separately supervised Cayu worker.

Register the task type with an existing CayuApp and run this handler in a
separate worker process. Importing this module does not start a worker.
"""
from __future__ import annotations

import json
from typing import Any

from cayu import Message
from cayu.sessions.requests import RunRequest
from cayu.tasks.queries import TaskQuery


def scc_task_query(task_type: str = "scc.execute") -> TaskQuery:
    return TaskQuery(type=task_type)


async def handle_scc_task(app: Any, task: Any, worker_id: str) -> None:
    """Execute one SCC-authorized task using the agent bound to its Cayu type."""
    if not task.assigned_agent_name:
        raise ValueError("SCC Cayu task type must declare an assigned_agent_name")
    if not isinstance(task.input, dict):
        raise ValueError("SCC task input must be an object")
    request_payload = task.input.get("request")
    scc_envelope = task.input.get("scc")
    if not isinstance(request_payload, dict) or not isinstance(scc_envelope, dict):
        raise ValueError("SCC task input must contain object fields 'scc' and 'request'")

    prompt = json.dumps(
        {"scc": scc_envelope, "request": request_payload},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    run_request = RunRequest(
        agent_name=task.assigned_agent_name,
        messages=[Message.text("user", prompt)],
        task_id=task.id,
        task_worker_id=worker_id,
        task_lease_expires_at=task.lease_expires_at,
    )
    async for _event in app.run(run_request):
        pass
