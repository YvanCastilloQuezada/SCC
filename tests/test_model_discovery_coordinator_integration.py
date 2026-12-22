from scc_core.model_discovery_coordinator import run_model_discovery
from scc_core.model_registry import ModelRegistry
from scc_core.model_registry_models import ModelCapability, RegisteredModel


def test_coordinator_persists_reports_through_real_registry_and_sqlite(
    tmp_path, monkeypatch
):
    db_path = tmp_path / "registry.sqlite"
    registry = ModelRegistry(db_path)
    model = RegisteredModel(
        model_id="integration-model",
        provider_name="test-provider",
        base_url="http://127.0.0.1:11800/v1",
        capabilities=[
            ModelCapability("coding", "verified", "approved SCC integration evidence"),
            ModelCapability("tool_calling", "declared", None),
        ],
        metadata={"owner_note": {"retain": True}},
    )
    registry.register(model)
    original_capabilities = [item.to_dict() for item in registry.get(model.model_id).capabilities]

    observed_kwargs = {}

    def fake_v6(**kwargs):
        observed_kwargs.update(kwargs)
        return {
            "schema_version": 6,
            "model_id": "integration-model",
            "status": "completed",
            "probes": {
                "chat_completion": {
                    "status": "verified",
                    "method": "live_chat_probe",
                    "evidence": "mocked integration probe",
                },
                "tool_calling": {
                    "status": "verified",
                    "method": "live_chat_probe",
                    "evidence": "mocked tool probe",
                },
            },
        }

    monkeypatch.setattr(
        "scc_core.model_discovery_coordinator.run_endpoint_discovery",
        fake_v6,
    )

    result = run_model_discovery(
        registry,
        model.model_id,
        max_tokens=12,
        tool_max_tokens=48,
    )

    assert result["status"] == "completed"
    assert result["selector_capabilities_modified"] is False
    assert observed_kwargs["max_tokens"] == 12
    assert observed_kwargs["tool_max_tokens"] == 48
    assert observed_kwargs["include_streaming"] is True

    # Re-open the same SQLite database through a fresh Registry instance.
    reopened_registry = ModelRegistry(db_path)
    persisted = reopened_registry.get(model.model_id)

    assert persisted is not None
    assert [item.to_dict() for item in persisted.capabilities] == original_capabilities
    assert persisted.metadata["owner_note"] == {"retain": True}

    expected_keys = {
        "discovery_v3",
        "discovery_v4",
        "discovery_v5",
        "discovery_v6",
        "discovery_coordinator",
    }
    assert expected_keys <= set(persisted.metadata)

    assert persisted.metadata["discovery_v3"] == result["reports"]["v3"]
    assert persisted.metadata["discovery_v4"] == result["reports"]["v4"]
    assert persisted.metadata["discovery_v5"] == result["reports"]["v5"]
    assert persisted.metadata["discovery_v6"] == result["reports"]["v6"]
    assert persisted.metadata["discovery_coordinator"]["artifact_association"] == "not_associated"



def test_coordinator_marks_valid_explicit_artifact_association(
    tmp_path, monkeypatch
):
    db_path = tmp_path / "registry-explicit.sqlite"
    registry = ModelRegistry(db_path)
    model = RegisteredModel(
        model_id="explicit-artifact-model",
        provider_name="test-provider",
        base_url="http://127.0.0.1:11800/v1",
        capabilities=[],
        metadata={},
    )
    registry.register(model)

    artifact_report = {
        "status": "inspected",
        "format": "gguf",
        "path": "explicit.gguf",
        "architecture": {},
        "metadata": {},
        "warnings": [],
    }
    monkeypatch.setattr(
        "scc_core.model_discovery_coordinator._inspect_explicit_artifact",
        lambda artifact_path, allowed_roots: artifact_report,
    )
    monkeypatch.setattr(
        "scc_core.model_discovery_coordinator.run_endpoint_discovery",
        lambda **kwargs: {
            "schema_version": 6,
            "model_id": "explicit-artifact-model",
            "status": "completed",
            "probes": {},
        },
    )

    result = run_model_discovery(
        registry,
        model.model_id,
        artifact_path=tmp_path / "explicit.gguf",
    )

    persisted = ModelRegistry(db_path).get(model.model_id)
    assert result["status"] == "completed"
    assert persisted is not None
    assert (
        persisted.metadata["discovery_coordinator"]["artifact_association"]
        == "explicit"
    )
