"""F26-A: tests for real Cayu event structure (payload-nested usage/status)."""
from __future__ import annotations

import pytest

from scc_core.cayu_evidence_verifier import verify_cayu_evidence
from scc_core.cayu_execution_evidence import CayuEventAccumulator, CayuEvidenceError


def _scc_block(task_id: str, operation_id: str) -> dict:
    return {
        "operation_id": operation_id,
        "project_id": "prj-1",
        "task_id": task_id,
        "actor_id": "worker-1",
        "action": "scc.execute",
        "payload_digest": "sha256:" + "a" * 64,
    }


def _real_events(task_id: str, operation_id: str) -> list[dict]:
    """Events in the exact shape Cayu 0.27.0 emits (payload-nested)."""
    return [
        {
            "type": "task.started",
            "id": "cayu_event_3",
            "payload": {
                "task_id": task_id,
                "task_status": "running",
                "task_type": "scc.execute",
            },
        },
        {
            "type": "model.completed",
            "id": "cayu_event_12",
            "payload": {
                "usage": {
                    "completion_tokens": 85,
                    "prompt_tokens": 329,
                    "total_tokens": 414,
                },
                "usage_metrics": {
                    "input_tokens": 329,
                    "output_tokens": 85,
                    "total_tokens": 414,
                },
                "model": "gemma-4-12B-coder",
                "provider_name": "scc_local_chat_completions",
            },
        },
        {
            "type": "task.completed",
            "id": "cayu_event_14",
            "payload": {
                "task_id": task_id,
                "task_status": "completed",
                "task_type": "scc.execute",
            },
        },
    ]


def _raw(task_id: str, operation_id: str, result) -> dict:
    return {
        "id": task_id,
        "runtime_execution_id": task_id,
        "status": "completed",
        "result": result,
        "error": None,
        "operation_id": operation_id,
        "scc": _scc_block(task_id, operation_id),
    }


def _store(task_id: str, operation_id: str, events: list[dict]):
    def get_execution(tid: str):
        if tid != task_id:
            return None
        return {
            "task_id": task_id,
            "operation_id": operation_id,
            "events": events,
        }
    return get_execution


def test_accumulator_reads_payload_nested_usage_and_status():
    acc = CayuEventAccumulator(
        task_id="t1", operation_id="op1", contract_digest="sha256:" + "b" * 64,
    )
    for ev in _real_events("t1", "op1"):
        acc.ingest(ev)
    evidence = acc.finalize()
    assert evidence.usage["total_tokens"] == 414
    assert evidence.usage["input_tokens"] == 329
    assert evidence.usage["output_tokens"] == 85
    assert evidence.scc_status == "SUCCEEDED"
    assert evidence.terminal_verified is True


def test_verifier_handles_real_payload_events_with_external_result():
    raw = _raw("t1", "op1", result={"answer": "from inspect"})
    store = _store("t1", "op1", _real_events("t1", "op1"))
    verified = verify_cayu_evidence(raw, get_execution=store)
    assert verified.actual_tokens == 414
    assert verified.usage_digest.startswith("sha256:")
    assert verified.evidence_digest.startswith("sha256:")


def test_verifier_uses_usage_metrics_when_usage_absent():
    events = _real_events("t1", "op1")
    for ev in events:
        if ev["type"] == "model.completed":
            del ev["payload"]["usage"]
    raw = _raw("t1", "op1", result={"answer": "ok"})
    store = _store("t1", "op1", events)
    verified = verify_cayu_evidence(raw, get_execution=store)
    assert verified.actual_tokens == 414


def test_verifier_fails_without_usage_in_either_location():
    events = _real_events("t1", "op1")
    for ev in events:
        if ev["type"] == "model.completed":
            del ev["payload"]["usage"]
            del ev["payload"]["usage_metrics"]
    raw = _raw("t1", "op1", result={"answer": "ok"})
    store = _store("t1", "op1", events)
    with pytest.raises(CayuEvidenceError, match="incomplete"):
        verify_cayu_evidence(raw, get_execution=store)


def test_verifier_fails_without_result_in_raw_or_events():
    events = _real_events("t1", "op1")
    raw = _raw("t1", "op1", result=None)
    store = _store("t1", "op1", events)
    with pytest.raises(CayuEvidenceError, match="incomplete"):
        verify_cayu_evidence(raw, get_execution=store)
