"""Tests for the Cayu evidence verifier that bridges inspect + result store."""
from __future__ import annotations

import hashlib
import json

import pytest

from scc_core.cayu_evidence_verifier import verify_cayu_evidence
from scc_core.cayu_execution_evidence import CayuEvidenceError


def _scc_block(task_id: str, operation_id: str) -> dict:
    return {
        "operation_id": operation_id,
        "project_id": "prj-1",
        "task_id": task_id,
        "actor_id": "worker-1",
        "action": "scc.execute",
        "payload_digest": "sha256:" + "a" * 64,
    }


def _raw(task_id: str = "cayu-1", operation_id: str = "op-1",
         status: str = "completed", result: dict | None = None) -> dict:
    return {
        "id": task_id,
        "runtime_execution_id": task_id,
        "status": status,
        "result": result if result is not None else {"answer": "ok"},
        "error": None,
        "operation_id": operation_id,
        "scc": _scc_block(task_id, operation_id),
    }


def _events(task_id: str = "cayu-1", operation_id: str = "op-1",
            status: str = "SUCCEEDED", with_usage: bool = True) -> list[dict]:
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


def _store(task_id: str, events: list[dict], operation_id: str = "op-1"):
    def get_execution(tid: str):
        if tid != task_id:
            return None
        return {
            "task_id": task_id,
            "operation_id": operation_id,
            "events": events,
        }
    return get_execution


def test_verifier_returns_complete_verified_evidence():
    raw = _raw()
    verified = verify_cayu_evidence(
        raw, get_execution=_store("cayu-1", _events())
    )
    assert verified.actual_tokens == 150
    assert verified.actual_cost_microunits == 2500
    assert verified.usage_digest.startswith("sha256:")
    assert verified.evidence_digest.startswith("sha256:")
    assert len(verified.usage_digest) == len("sha256:") + 64
    assert len(verified.evidence_digest) == len("sha256:") + 64


def test_verifier_is_deterministic():
    raw = _raw()
    store = _store("cayu-1", _events())
    first = verify_cayu_evidence(raw, get_execution=store)
    second = verify_cayu_evidence(raw, get_execution=store)
    assert first.usage_digest == second.usage_digest
    assert first.evidence_digest == second.evidence_digest


def test_verifier_rejects_missing_persisted_record():
    raw = _raw()
    with pytest.raises(CayuEvidenceError, match="no persisted SCC execution"):
        verify_cayu_evidence(raw, get_execution=lambda _tid: None)


def test_verifier_rejects_missing_usage_events():
    raw = _raw()
    with pytest.raises(CayuEvidenceError, match="incomplete"):
        verify_cayu_evidence(
            raw, get_execution=_store("cayu-1", _events(with_usage=False))
        )


def test_verifier_rejects_non_terminal_status():
    raw = _raw(status="running")
    with pytest.raises(CayuEvidenceError, match="terminal"):
        verify_cayu_evidence(
            raw, get_execution=_store("cayu-1", _events())
        )


def test_verifier_rejects_status_disagreement():
    raw = _raw(status="failed")
    with pytest.raises(CayuEvidenceError, match="disagrees"):
        verify_cayu_evidence(
            raw, get_execution=_store("cayu-1", _events(status="SUCCEEDED"))
        )


def test_verifier_rejects_task_id_mismatch():
    raw = _raw(task_id="cayu-1")
    raw["runtime_execution_id"] = "cayu-other"
    with pytest.raises(CayuEvidenceError, match="disagree"):
        verify_cayu_evidence(
            raw, get_execution=_store("cayu-1", _events())
        )


def test_verifier_accepts_missing_scc_block_with_fallback_digest():
    """After F26-B v10, raw.scc is optional; contract_digest falls back to task+operation."""
    raw = _raw()
    raw.pop("scc")
    verified = verify_cayu_evidence(
        raw, get_execution=_store("cayu-1", _events())
    )
    assert verified.actual_tokens == 150
    assert verified.usage_digest.startswith("sha256:")
    assert verified.evidence_digest.startswith("sha256:")


def test_verifier_fallback_digest_is_deterministic_without_scc():
    raw = _raw()
    raw.pop("scc")
    store = _store("cayu-1", _events())
    first = verify_cayu_evidence(raw, get_execution=store)
    second = verify_cayu_evidence(raw, get_execution=store)
    assert first.evidence_digest == second.evidence_digest
    assert first.usage_digest == second.usage_digest


def test_verifier_rejects_operation_id_mismatch():
    raw = _raw(operation_id="op-1")
    store = _store("cayu-1", _events(operation_id="op-other"), operation_id="op-other")
    with pytest.raises(CayuEvidenceError):
        verify_cayu_evidence(raw, get_execution=store)


def test_verifier_accepts_evidence_without_cost():
    raw = _raw()
    events = _events()
    for event in events:
        event.pop("cost", None)
    verified = verify_cayu_evidence(
        raw, get_execution=_store("cayu-1", events)
    )
    assert verified.actual_tokens == 150
    assert verified.actual_cost_microunits is None
