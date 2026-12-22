import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

import integration.cayu.scc_task_worker as module


class FakeStore:
    pass


class FakeTask:
    id = "task-test-001"
    assigned_agent_name = "scc_executor"
    lease_expires_at = datetime(2030, 1, 1, tzinfo=timezone.utc)
    input = {
        "scc": {"operation_id": "operation-test-001"},
        "request": {"prompt": "test"},
    }


class FakeApp:
    def __init__(self, events):
        self.task_store = FakeStore()
        self.events = events

    async def run(self, request):
        for event in self.events:
            yield event


def good_events():
    return [
        {"type": "model.text.delta", "payload": {"delta": "SCC_OK"}},
        {"type": "model.completed", "payload": {}},
        {"type": "task.completed", "payload": {}},
    ]


def test_success_persists_then_completes_native_task(monkeypatch):
    calls = []
    monkeypatch.setattr(module, "save_execution",
                        lambda **kw: calls.append(("save", kw)))
    async def complete(store, task, worker_id, result):
        calls.append(("complete", store, task, worker_id, result))
    async def fail(*args):
        calls.append(("fail", args))
    monkeypatch.setattr(module, "complete_managed_task", complete)
    monkeypatch.setattr(module, "fail_managed_task", fail)

    asyncio.run(module.handle_scc_task(FakeApp(good_events()), FakeTask(), "worker-1"))

    assert [c[0] for c in calls] == ["save", "complete"]
    assert calls[0][1]["status"] == "completed"
    assert calls[0][1]["result"]["final_answer"] == "SCC_OK"
    assert calls[1][3] == "worker-1"
    assert calls[1][4]["final_answer"] == "SCC_OK"


def test_invalid_final_result_fails_native_task(monkeypatch):
    calls = []
    monkeypatch.setattr(module, "save_execution",
                        lambda **kw: calls.append(("save", kw)))
    async def complete(*args):
        calls.append(("complete", args))
    async def fail(store, task, worker_id, error):
        calls.append(("fail", error))
    monkeypatch.setattr(module, "complete_managed_task", complete)
    monkeypatch.setattr(module, "fail_managed_task", fail)

    events = [
        {"type": "model.completed", "payload": {}},
        {"type": "task.completed", "payload": {}},
    ]
    with pytest.raises(RuntimeError, match="non-empty model.text.delta"):
        asyncio.run(module.handle_scc_task(FakeApp(events), FakeTask(), "worker-1"))

    assert calls[-1][0] == "fail"
    assert calls[-1][1]["error_type"] == "RuntimeError"
    assert not any(c[0] == "complete" for c in calls)


def test_auxiliary_persistence_failure_fails_native_task(monkeypatch):
    calls = []
    def broken_save(**kw):
        raise OSError("storage unavailable")
    async def complete(*args):
        calls.append("complete")
    async def fail(store, task, worker_id, error):
        calls.append(("fail", error))
    monkeypatch.setattr(module, "save_execution", broken_save)
    monkeypatch.setattr(module, "complete_managed_task", complete)
    monkeypatch.setattr(module, "fail_managed_task", fail)

    with pytest.raises(OSError, match="storage unavailable"):
        asyncio.run(module.handle_scc_task(
            FakeApp(good_events()), FakeTask(), "worker-1"
        ))

    assert calls[0][0] == "fail"
    assert calls[0][1]["error_type"] == "OSError"
    assert "complete" not in calls


def test_native_completion_failure_does_not_attempt_false_failure(monkeypatch):
    calls = []
    monkeypatch.setattr(module, "save_execution", lambda **kw: calls.append("save"))
    async def complete(*args):
        calls.append("complete")
        raise RuntimeError("claim lost")
    async def fail(*args):
        calls.append("fail")
    monkeypatch.setattr(module, "complete_managed_task", complete)
    monkeypatch.setattr(module, "fail_managed_task", fail)

    with pytest.raises(RuntimeError, match="claim lost"):
        asyncio.run(module.handle_scc_task(
            FakeApp(good_events()), FakeTask(), "worker-1"
        ))

    assert calls == ["save", "complete"]
