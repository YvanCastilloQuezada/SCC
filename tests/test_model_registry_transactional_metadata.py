import pytest

from scc_core.model_registry import ModelRegistry
from scc_core.model_registry_models import ModelCapability, RegisteredModel


def make_model():
    return RegisteredModel(
        model_id="unit-model",
        provider_name="test-provider",
        base_url="http://127.0.0.1:11800/v1",
        capabilities=[ModelCapability("coding", "verified", "verified by SCC test evidence")],
        metadata={"owner_note": {"keep": True}},
    )


def test_update_metadata_merges_atomically_without_changing_capabilities(tmp_path):
    registry = ModelRegistry(tmp_path / "registry.sqlite")
    registry.register(make_model())
    before = registry.get("unit-model")
    original_caps = [cap.to_dict() for cap in before.capabilities]

    registry.update_metadata("unit-model", {
        "discovery_v3": {"architecture_type": "moe"},
        "discovery_v6": {"status": "completed"},
    })
    after = registry.get("unit-model")

    assert [cap.to_dict() for cap in after.capabilities] == original_caps
    assert after.metadata["owner_note"] == {"keep": True}
    assert after.metadata["discovery_v3"] == {"architecture_type": "moe"}
    assert after.metadata["discovery_v6"] == {"status": "completed"}


def test_stale_register_cannot_erase_discovery_reports(tmp_path):
    registry = ModelRegistry(tmp_path / "registry.sqlite")
    registry.register(make_model())
    stale = registry.get("unit-model")

    registry.update_metadata("unit-model", {
        "discovery_v5": {"capabilities": {"tool_calling": {"status": "verified"}}}
    })
    stale.metadata["later_user_note"] = "preserve this update too"
    registry.register(stale)

    persisted = registry.get("unit-model")
    assert persisted.metadata["discovery_v5"]["capabilities"]["tool_calling"]["status"] == "verified"
    assert persisted.metadata["later_user_note"] == "preserve this update too"
    assert persisted.metadata["owner_note"] == {"keep": True}


def test_update_metadata_rejects_non_discovery_keys(tmp_path):
    registry = ModelRegistry(tmp_path / "registry.sqlite")
    registry.register(make_model())

    with pytest.raises(ValueError, match="not writable"):
        registry.update_metadata("unit-model", {"capabilities": []})


def test_update_metadata_rejects_unknown_model(tmp_path):
    registry = ModelRegistry(tmp_path / "registry.sqlite")

    with pytest.raises(KeyError, match="not registered"):
        registry.update_metadata("missing-model", {"discovery_v3": {"status": "unknown"}})


def test_update_metadata_requires_non_empty_mapping(tmp_path):
    registry = ModelRegistry(tmp_path / "registry.sqlite")
    registry.register(make_model())

    with pytest.raises(ValueError, match="non-empty"):
        registry.update_metadata("unit-model", {})


def test_update_metadata_rolls_back_after_successful_sql_update(
    tmp_path, monkeypatch
):
    registry = ModelRegistry(tmp_path / "rollback-registry.sqlite")
    registry.register(make_model())

    original_connect = registry.store._connect
    state = {"update_executed": False}

    class FailAfterUpdate:
        def __init__(self, connection):
            self.connection = connection

        def __enter__(self):
            self.connection.__enter__()
            return self

        def __exit__(self, exc_type, exc_value, traceback):
            return self.connection.__exit__(
                exc_type, exc_value, traceback
            )

        def execute(self, sql, parameters=()):
            cursor = self.connection.execute(sql, parameters)

            normalized = " ".join(sql.upper().split())

            if normalized.startswith("UPDATE SCC_MODEL_REGISTRY "):
                state["update_executed"] = True
                raise RuntimeError("injected failure after SQL update")

            return cursor

        def __getattr__(self, name):
            return getattr(self.connection, name)

    monkeypatch.setattr(
        registry.store,
        "_connect",
        lambda: FailAfterUpdate(original_connect()),
    )

    with pytest.raises(RuntimeError, match="injected failure"):
        registry.update_metadata(
            "unit-model",
            {"discovery_v5": {"status": "verified"}},
        )

    assert state["update_executed"] is True

    # Restore the normal connection before reading persisted state.
    monkeypatch.setattr(registry.store, "_connect", original_connect)

    persisted = registry.get("unit-model")

    assert persisted is not None
    assert "discovery_v5" not in persisted.metadata
    assert persisted.metadata["owner_note"] == {"keep": True}
