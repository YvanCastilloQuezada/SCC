"""Tests for SCC-authorized Cayu evidence verification."""
from __future__ import annotations

import pytest

from scc_core.cayu_evidence_verifier import verify_cayu_evidence
from scc_core.cayu_execution_evidence import CayuEvidenceError


def _context(task_id="cayu-1", operation_id="op-1"):
    return {
        "operation_id": operation_id,
        "project_id": "prj-1",
        "task_id": task_id,
        "actor_id": "worker-1",
        "action": "scc.execute",
        "payload_digest": "sha256:" + "a" * 64,
        "runtime_execution_id": task_id,
    }


def _raw(task_id="cayu-1", operation_id="op-1",
         status="completed", result=None):
    return {
        "id": task_id,
        "runtime_execution_id": task_id,
        "status": status,
        "result": result if result is not None else {"answer": "ok"},
        "error": None,
        "operation_id": operation_id,
    }


def _events(task_id="cayu-1", operation_id="op-1",
            status="SUCCEEDED", with_usage=True):
    events = [
        {
            "type": "task.started",
            "task_id": task_id,
            "operation_id": operation_id,
            "runtime_execution_id": task_id,
        },
    ]
    if with_usage:
        events.append({
            "type": "model.completed",
            "task_id": task_id,
            "operation_id": operation_id,
            "runtime_execution_id": task_id,
            "usage": {
                "input_tokens": 120,
                "output_tokens": 30,
                "total_tokens": 150,
            },
            "cost": "0.0025",
        })
    events.append({
        "type": "task.completed",
        "task_id": task_id,
        "operation_id": operation_id,
        "runtime_execution_id": task_id,
        "status": status,
        "result": {"answer": "ok"},
    })
    return events


_DEFAULT_RESULT = object()


def _store(task_id, events, operation_id="op-1",
           result=_DEFAULT_RESULT):
    persisted_result = (
        {"answer": "ok"} if result is _DEFAULT_RESULT else result
    )

    def get_execution(tid):
        if tid != task_id:
            return None
        return {
            "task_id": task_id,
            "operation_id": operation_id,
            "events": events,
            "result": persisted_result,
        }
    return get_execution


def test_verifier_returns_complete_verified_evidence():
    verified = verify_cayu_evidence(
        _raw(),
        operation_context=_context(),
        get_execution=_store("cayu-1", _events()),
    )
    assert verified.actual_tokens == 150
    assert verified.actual_cost_microunits == 2500
    assert verified.usage_digest.startswith("sha256:")
    assert verified.evidence_digest.startswith("sha256:")
    assert len(verified.usage_digest) == 71
    assert len(verified.evidence_digest) == 71


def test_verifier_is_deterministic():
    raw = _raw()
    context = _context()
    store = _store("cayu-1", _events())

    first = verify_cayu_evidence(
        raw, operation_context=context, get_execution=store
    )
    second = verify_cayu_evidence(
        raw, operation_context=context, get_execution=store
    )
    assert first.usage_digest == second.usage_digest
    assert first.evidence_digest == second.evidence_digest


def test_verifier_rejects_missing_persisted_record():
    with pytest.raises(CayuEvidenceError, match="no persisted SCC execution"):
        verify_cayu_evidence(
            _raw(),
            operation_context=_context(),
            get_execution=lambda _tid: None,
        )


def test_verifier_rejects_missing_persisted_result():
    with pytest.raises(CayuEvidenceError, match="persisted execution result"):
        verify_cayu_evidence(
            _raw(),
            operation_context=_context(),
            get_execution=_store(
                "cayu-1", _events(), result=None
            ),
        )


def test_verifier_rejects_missing_usage_events():
    with pytest.raises(CayuEvidenceError, match="incomplete"):
        verify_cayu_evidence(
            _raw(),
            operation_context=_context(),
            get_execution=_store(
                "cayu-1", _events(with_usage=False)
            ),
        )


def test_verifier_rejects_non_terminal_status():
    with pytest.raises(CayuEvidenceError, match="terminal"):
        verify_cayu_evidence(
            _raw(status="running"),
            operation_context=_context(),
            get_execution=_store("cayu-1", _events()),
        )


def test_verifier_rejects_status_disagreement():
    with pytest.raises(CayuEvidenceError, match="disagrees"):
        verify_cayu_evidence(
            _raw(status="failed"),
            operation_context=_context(),
            get_execution=_store(
                "cayu-1", _events(status="SUCCEEDED")
            ),
        )


def test_verifier_rejects_task_id_mismatch():
    raw = _raw()
    raw["runtime_execution_id"] = "cayu-other"

    with pytest.raises(CayuEvidenceError, match="disagree"):
        verify_cayu_evidence(
            raw,
            operation_context=_context(),
            get_execution=_store("cayu-1", _events()),
        )


def test_verifier_does_not_require_raw_scc_block():
    raw = _raw()
    raw.pop("scc", None)

    verified = verify_cayu_evidence(
        raw,
        operation_context=_context(),
        get_execution=_store("cayu-1", _events()),
    )
    assert verified.actual_tokens == 150


def test_verifier_is_deterministic_without_raw_scc_block():
    raw = _raw()
    raw.pop("scc", None)
    context = _context()
    store = _store("cayu-1", _events())

    first = verify_cayu_evidence(
        raw, operation_context=context, get_execution=store
    )
    second = verify_cayu_evidence(
        raw, operation_context=context, get_execution=store
    )
    assert first.evidence_digest == second.evidence_digest
    assert first.usage_digest == second.usage_digest


def test_verifier_rejects_operation_id_mismatch():
    with pytest.raises(CayuEvidenceError):
        verify_cayu_evidence(
            _raw(operation_id="op-1"),
            operation_context=_context(operation_id="op-1"),
            get_execution=_store(
                "cayu-1",
                _events(operation_id="op-other"),
                operation_id="op-other",
            ),
        )


def test_verifier_accepts_evidence_without_cost():
    events = _events()
    for event in events:
        event.pop("cost", None)

    verified = verify_cayu_evidence(
        _raw(),
        operation_context=_context(),
        get_execution=_store("cayu-1", events),
    )
    assert verified.actual_tokens == 150
    assert verified.actual_cost_microunits is None


def test_verifier_rejects_context_for_another_task():
    with pytest.raises(CayuEvidenceError, match="task_id"):
        verify_cayu_evidence(
            _raw(),
            operation_context=_context(task_id="another-task"),
            get_execution=_store("cayu-1", _events()),
        )


def test_verifier_rejects_context_for_another_operation():
    with pytest.raises(CayuEvidenceError, match="operation_id"):
        verify_cayu_evidence(
            _raw(),
            operation_context=_context(operation_id="another-operation"),
            get_execution=_store("cayu-1", _events()),
        )
