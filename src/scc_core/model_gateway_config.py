"""Environment-backed configuration for the OpenAI-compatible model gateway."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Mapping

from .errors import ValidationError
from .model_gateway import OpenAICompatibleModel


@dataclass(frozen=True)
class ModelGatewayConfig:
    base_url: str
    model: str
    api_key: str | None = field(default=None, repr=False)
    timeout_seconds: float = 60.0
    max_tokens: int = 2048

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> "ModelGatewayConfig":
        values = os.environ if environ is None else environ
        base_url = values.get("SCC_MODEL_BASE_URL", "").strip()
        model = values.get("SCC_MODEL_NAME", "").strip()
        if not base_url:
            raise ValidationError("SCC_MODEL_BASE_URL is required")
        if not model:
            raise ValidationError("SCC_MODEL_NAME is required")
        try:
            timeout = float(values.get("SCC_MODEL_TIMEOUT_SECONDS", "60"))
            max_tokens = int(values.get("SCC_MODEL_MAX_TOKENS", "2048"))
        except (TypeError, ValueError):
            raise ValidationError("model timeout and max tokens must be numeric") from None
        api_key = values.get("SCC_MODEL_API_KEY") or None
        return cls(
            base_url=base_url,
            model=model,
            api_key=api_key,
            timeout_seconds=timeout,
            max_tokens=max_tokens,
        )

    def build_model(self) -> OpenAICompatibleModel:
        return OpenAICompatibleModel(
            base_url=self.base_url,
            model=self.model,
            api_key=self.api_key,
            timeout_seconds=self.timeout_seconds,
            max_tokens=self.max_tokens,
        )

    def verify_provider(self) -> None:
        self.build_model().check_model_available()
