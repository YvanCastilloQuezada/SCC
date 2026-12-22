"""SCC Model Registry — API pública. SCC es propietario del catálogo."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from .model_registry_models import ModelCapability, RegisteredModel
from .model_registry_store import ModelRegistryStore

_KNOWN_CAPABILITIES = {"text_generation", "long_context", "coding", "tool_calling", "review", "reasoning_content"}


class ModelRegistry:
    def __init__(self, db_path: Path | str | None = None) -> None:
        self.store = ModelRegistryStore(db_path)

    def register(self, model: RegisteredModel) -> None:
        self.store.register(model)

    def update_metadata(self, model_id: str, updates: dict) -> None:
        self.store.update_metadata(model_id, updates)

    def get(self, model_id: str) -> RegisteredModel | None:
        return self.store.get(model_id)

    def list(self) -> list[RegisteredModel]:
        return self.store.list()

    def resolve(self, provider_name: str, model_name: str) -> RegisteredModel | None:
        return self.store.resolve(provider_name, model_name)

    def mark_verified(self, model_id: str, capability_name: str, evidence: str) -> None:
        if capability_name not in _KNOWN_CAPABILITIES:
            raise ValueError(f"capability desconocida: {capability_name}")
        if not evidence or len(evidence.strip()) < 10:
            raise ValueError("evidence debe tener al menos 10 caracteres")
        model = self.store.get(model_id)
        if model is None:
            raise KeyError(f"modelo no registrado: {model_id}")
        caps = [c for c in model.capabilities if c.name != capability_name]
        caps.append(
            ModelCapability(name=capability_name, status="verified", evidence=evidence.strip())
        )
        model.capabilities = caps
        model.last_verified_at = datetime.now(timezone.utc).isoformat()
        self.store.register(model)

    def seed_gemma_models(self) -> list[RegisteredModel]:
        primary = RegisteredModel(
            model_id="gemma-4-12B-coder",
            provider_name="scc_local_coder",
            base_url="http://127.0.0.1:11800/v1",
            family="gemma-4-coder",
            context_window=98304,
            max_output_tokens=4096,
            quantization="IQ4_XS",
            parameters_billion=11.91,
            capabilities=[
                ModelCapability("text_generation", "verified", "INFERENCE_OK 2026-12-16"),
                ModelCapability("tool_calling", "declared", None),
            ],
            metadata={"scc_output_cap": 4096, "compactor_output_cap": 1024},
        )
        reviewer = RegisteredModel(
            model_id="gemma-4-E2B-it",
            provider_name="scc_local_reviewer",
            base_url="http://127.0.0.1:11801/v1",
            family="gemma-4",
            context_window=98304,
            max_output_tokens=2048,
            quantization="Q4_K_S",
            parameters_billion=4.65,
            capabilities=[
                ModelCapability("text_generation", "verified", "INFERENCE_OK 2026-12-16"),
                ModelCapability("tool_calling", "declared", None),
            ],
            metadata={"scc_output_cap": 2048, "compactor_output_cap": 1024},
        )
        self.register(primary)
        self.register(reviewer)
        return [primary, reviewer]
