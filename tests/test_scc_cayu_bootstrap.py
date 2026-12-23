from __future__ import annotations

import importlib.util

import pytest


pytestmark = pytest.mark.skipif(
    importlib.util.find_spec("cayu") is None,
    reason="Cayu 0.27.0 source must be on PYTHONPATH for bootstrap contract tests",
)


def test_cayu_factory_registers_the_scc_task_type_without_starting_workers(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    monkeypatch.setenv("SCC_ROOT", str(tmp_path))
    monkeypatch.setenv("CAYU_DATA_DIR", str(tmp_path / "var" / "cayu"))
    monkeypatch.setenv("CAYU_DB_PATH", str(tmp_path / "var" / "cayu" / "tasks.sqlite3"))
    monkeypatch.setenv("CAYU_MODEL_BASE_URL", "http://127.0.0.1:8080/v1")
    monkeypatch.setenv("CAYU_MODEL_NAME", "test-model")
    monkeypatch.setenv("CAYU_AGENT_NAME", "scc_executor_test")
    monkeypatch.setenv("CAYU_SCC_TASK_TYPE", "scc.execute.test")

    from integration.cayu.cayu_app_factory import build_cayu_app

    app, task_store = build_cayu_app()
    declarations = app.list_task_types()

    assert [item.name for item in declarations] == ["scc.execute.test"]
    assert declarations[0].agent_name == "scc_executor_test"
    assert set(declarations[0].input_schema["required"]) == {"scc", "request"}
    assert (tmp_path / "var" / "cayu" / "tasks.sqlite3").exists()
    assert task_store is app.task_store
