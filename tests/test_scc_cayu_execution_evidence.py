import pytest

from scc_core.cayu_execution_evidence import (
    CayuEventAccumulator,
    CayuEvidenceError,
)


def make_accumulator():
    return CayuEventAccumulator(
        task_id="task-001",
        operation_id="operation-001",
        contract_digest="contract-sha256",
    )


def test_accumulates_result_status_usage_and_digest():
    collector = make_accumulator()
    collector.ingest({
        "event": "progress",
        "task_id": "task-001",
        "operation_id": "operation-001",
        "runtime_execution_id": "run-001",
    })
    collector.ingest({
        "event": "completed",
        "task_id": "task-001",
        "operation_id": "operation-001",
        "runtime_execution_id": "run-001",
        "status": "SUCCEEDED",
        "result": {"answer": "verified"},
        "usage": {
            "input_tokens": 120,
            "output_tokens": 30,
            "total_tokens": 150,
        },
        "cost": "0.0025",
    })

    evidence = collector.finalize()

    assert evidence.complete is True
    assert evidence.task_id == "task-001"
    assert evidence.operation_id == "operation-001"
    assert evidence.runtime_execution_id == "run-001"
    assert evidence.scc_status == "SUCCEEDED"
    assert evidence.result == {"answer": "verified"}
    assert evidence.usage["total_tokens"] == 150
    assert evidence.cost == "0.0025"
    assert len(evidence.evidence_digest) == 64


def test_rejects_event_from_another_task():
    collector = make_accumulator()

    with pytest.raises(CayuEvidenceError, match="otro task_id"):
        collector.ingest({"task_id": "task-OTHER"})


def test_rejects_operation_mismatch():
    collector = make_accumulator()

    with pytest.raises(CayuEvidenceError, match="otro operation_id"):
        collector.ingest({"operation_id": "operation-OTHER"})


def test_rejects_execution_identity_switch():
    collector = make_accumulator()
    collector.ingest({"execution_id": "run-001"})

    with pytest.raises(CayuEvidenceError, match="runtime_execution_id"):
        collector.ingest({"execution_id": "run-002"})


def test_incomplete_evidence_cannot_be_settled():
    collector = make_accumulator()
    collector.ingest({"status": "SUCCEEDED"})

    evidence = collector.finalize()

    assert evidence.terminal_verified is True
    assert evidence.complete is False
    assert evidence.result_present is False
    assert evidence.usage_present is False


def test_digest_is_deterministic_for_same_event_sequence():
    events = [
        {"event": "started", "task_id": "task-001"},
        {"status": "FAILED", "result": {"reason": "test"}},
    ]

    first = make_accumulator()
    second = make_accumulator()

    for event in events:
        first.ingest(event)
        second.ingest(event)

    assert first.finalize().evidence_digest == (
        second.finalize().evidence_digest
    )
