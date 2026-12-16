"""SCC Model Registry — modelos de dominio. Sin dependencias de CAYU."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Literal

CapabilityStatus = Literal["declared", "inferred", "verified"]


@dataclass(frozen=True)
class ModelCapability:
    name: str
    status: CapabilityStatus
    evidence: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "status": self.status, "evidence": self.evidence}


@dataclass
class RegisteredModel:
    model_id: str
    provider_name: str
    base_url: str
    family: str | None = None
    context_window: int | None = None
    max_output_tokens: int | None = None
    quantization: str | None = None
    parameters_billion: float | None = None
    capabilities: list[ModelCapability] = field(default_factory=list)
    registered_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    last_verified_at: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def capability(self, name: str) -> ModelCapability | None:
        for c in self.capabilities:
            if c.name == name:
                return c
        return None

    def to_dict(self) -> dict[str, Any]:
        return {
            "model_id": self.model_id,
            "provider_name": self.provider_name,
            "base_url": self.base_url,
            "family": self.family,
            "context_window": self.context_window,
            "max_output_tokens": self.max_output_tokens,
            "quantization": self.quantization,
            "parameters_billion": self.parameters_billion,
            "capabilities": [c.to_dict() for c in self.capabilities],
            "registered_at": self.registered_at,
            "last_verified_at": self.last_verified_at,
            "metadata": self.metadata,
        }
