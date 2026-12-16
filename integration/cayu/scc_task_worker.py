"""SCC task handler for Cayu's native worker."""
from __future__ import annotations

import json
from typing import Any

from cayu import Message
from cayu.sessions.requests import RunRequest
from cayu.tasks.queries import TaskQuery
from cayu.tasks.worker import complete_managed_task, fail_managed_task

from scc_core.cayu_result_store import save_execution


def scc_task_query(task_type: str = "scc.execute") -> TaskQuery:
    return TaskQuery(type=task_type)


def _event_value(event: Any) -> Any:
    if event is None or isinstance(event, (str, int, float, bool)):
        return event
    if isinstance(event, dict):
        return {str(k): _event_value(v) for k, v in event.items()}
    if isinstance(event, (list, tuple)):
        return [_event_value(v) for v in event]
    for method in ("model_dump", "dict"):
        fn = getattr(event, method, None)
        if callable(fn):
            try:
                return _event_value(fn())
            except Exception:
                pass
    if hasattr(event, "__dict__"):
        try:
            return {
                str(k): _event_value(v)
                for k, v in vars(event).items()
                if not str(k).startswith("_")
            }
        except Exception:
            pass
    return {"type": type(event).__name__, "representation": str(event)[:4000]}


def _extract_final_answer(events: list[Any]) -> dict[str, Any]:
    """Extract only final model text and require terminal completion events."""
    fragments: list[str] = []
    model_completed = False
    task_completed = False

    for event in events:
        if not isinstance(event, dict):
            continue

        event_type = event.get("type")
        payload = event.get("payload")

        if event_type == "model.text.delta":
            if isinstance(payload, dict):
                delta = payload.get("delta")
                if isinstance(delta, str) and delta:
                    fragments.append(delta)

        elif event_type == "model.completed":
            model_completed = True

        elif event_type == "task.completed":
            task_completed = True

    final_answer = "".join(fragments).strip()

    missing = []
    if not model_completed:
        missing.append("model.completed")
    if not task_completed:
        missing.append("task.completed")
    if not final_answer:
        missing.append("non-empty model.text.delta")

    if missing:
        raise RuntimeError(
            "SCC execution did not produce a verifiable final result; "
            "missing: " + ", ".join(missing)
        )

    return {
        "final_answer": final_answer,
        "source": "model.text.delta",
        "model_completed": True,
        "task_completed": True,
    }


async def handle_scc_task(app: Any, task: Any, worker_id: str) -> None:
    """Execute an SCC task and terminalize it through Cayu's native worker API."""
    task_store = getattr(app, "task_store", None)
    if task_store is None:
        raise RuntimeError("CayuApp does not expose its native task_store")

    events: list[Any] = []
    operation_id = None

    try:
        if not task.assigned_agent_name:
            raise ValueError("SCC Cayu task type must declare an assigned_agent_name")
        if not isinstance(task.input, dict):
            raise ValueError("SCC task input must be an object")

        request_payload = task.input.get("request")
        scc_envelope = task.input.get("scc")
        if not isinstance(request_payload, dict) or not isinstance(scc_envelope, dict):
            raise ValueError("SCC task input must contain object fields 'scc' and 'request'")

        operation_id = scc_envelope.get("operation_id")
        if not isinstance(operation_id, str) or not operation_id.strip():
            raise ValueError("SCC task requires a non-empty operation_id")

        prompt = json.dumps(
            {"scc": scc_envelope, "request": request_payload},
            ensure_ascii=False, sort_keys=True, separators=(",", ":"),
        )
        run_request = RunRequest(
            agent_name=task.assigned_agent_name,
            messages=[Message.text("user", prompt)],
            task_id=task.id,
            task_worker_id=worker_id,
            task_lease_expires_at=task.lease_expires_at,
        )

        async for event in app.run(run_request):
            events.append(_event_value(event))

        result = _extract_final_answer(events)

    except Exception as exc:
        error_payload = {
            "error_type": type(exc).__name__,
            "message": str(exc)[:2000],
        }
        if isinstance(operation_id, str) and operation_id.strip():
            try:
                save_execution(
                    task_id=str(task.id),
                    operation_id=operation_id,
                    status="failed",
                    events=events,
                    error=f"{type(exc).__name__}: {str(exc)[:2000]}",
                )
            except Exception:
                # The native task failure must not depend on auxiliary storage.
                pass

        await fail_managed_task(task_store, task, worker_id, error_payload)
        raise

    # Persist the verifiable result before terminalizing the native Cayu task.
    try:
        save_execution(
            task_id=str(task.id),
            operation_id=operation_id,
            status="completed",
            events=events,
            result=result,
        )
    except Exception as exc:
        error_payload = {
            "error_type": type(exc).__name__,
            "message": ("Could not persist SCC execution result: " + str(exc))[:2000],
        }
        await fail_managed_task(task_store, task, worker_id, error_payload)
        raise

    # If the claim was lost, let Cayu enforce its native claim/lease rules.
    # Do not overwrite the persisted successful inference with a false failure.
    await complete_managed_task(task_store, task, worker_id, result)
