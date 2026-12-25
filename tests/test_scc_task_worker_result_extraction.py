import pytest

from integration.cayu.scc_task_worker import _extract_final_answer


def test_concatenates_model_text_delta_fragments():
    events = [
        {"type": "model.thinking.delta", "payload": {"delta": "NO INCLUIR"}},
        {"type": "model.text.delta", "payload": {"delta": "SCC"}},
        {"type": "model.text.delta", "payload": {"delta": "_CAYU_E2E_OK"}},
        {"type": "model.completed", "payload": {"finish_reason": "stop"}},
        {"type": "task.completed", "payload": {}},
    ]

    result = _extract_final_answer(events)

    assert result["final_answer"] == "SCC_CAYU_E2E_OK"
    assert result["source"] == "model.text.delta"
    assert result["model_completed"] is True
    assert result["task_completed"] is True


def test_rejects_missing_model_completion():
    events = [
        {"type": "model.text.delta", "payload": {"delta": "respuesta"}},
        {"type": "task.completed", "payload": {}},
    ]

    with pytest.raises(RuntimeError, match="model.completed"):
        _extract_final_answer(events)


def test_rejects_missing_task_completion():
    events = [
        {"type": "model.text.delta", "payload": {"delta": "respuesta"}},
        {"type": "model.completed", "payload": {}},
    ]

    with pytest.raises(RuntimeError, match="task.completed"):
        _extract_final_answer(events)


def test_rejects_empty_final_answer():
    events = [
        {"type": "model.thinking.delta", "payload": {"delta": "solo pensamiento"}},
        {"type": "model.completed", "payload": {}},
        {"type": "task.completed", "payload": {}},
    ]

    with pytest.raises(RuntimeError, match="non-empty model.text.delta"):
        _extract_final_answer(events)
