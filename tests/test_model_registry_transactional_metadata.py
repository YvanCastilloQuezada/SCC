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
