"""SCC Model Registry — API HTTP.

SCC es propietario del catálogo. CAYU consume por HTTP.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from .model_registry import ModelRegistry
from .model_registry_models import ModelCapability, RegisteredModel
from .model_registry_selection import (
    SelectionConstraints,
    rank_for_task,
    select_for_task,
)


class CapabilityIn(BaseModel):
    name: str
    status: str
    evidence: str | None = None


class ModelIn(BaseModel):
    model_id: str
    provider_name: str
    base_url: str
    family: str | None = None
    context_window: int | None = None
    max_output_tokens: int | None = None
    quantization: str | None = None
    parameters_billion: float | None = None
    capabilities: list[CapabilityIn] = []
    metadata: dict[str, Any] = {}


class SelectRequest(BaseModel):
    task_type: str
    min_tps: float | None = None
    min_context_window: int | None = None
    require_reasoning: bool = False


class VerifyRequest(BaseModel):
    capability_name: str
    evidence: str


def build_app(db_path: Path | str | None = None) -> FastAPI:
    registry = ModelRegistry(db_path)
    app = FastAPI(title="SCC Model Registry", version="0.1.0")

    @app.get("/registry/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/registry/models")
    def list_models() -> list[dict[str, Any]]:
        return [m.to_dict() for m in registry.list()]

    @app.get("/registry/models/{model_id}")
    def get_model(model_id: str) -> dict[str, Any]:
        m = registry.get(model_id)
        if m is None:
            raise HTTPException(status_code=404, detail="model not found")
        return m.to_dict()

    @app.post("/registry/models")
    def register_model(payload: ModelIn) -> dict[str, Any]:
        model = RegisteredModel(
            model_id=payload.model_id,
            provider_name=payload.provider_name,
            base_url=payload.base_url,
            family=payload.family,
            context_window=payload.context_window,
            max_output_tokens=payload.max_output_tokens,
            quantization=payload.quantization,
            parameters_billion=payload.parameters_billion,
            capabilities=[
                ModelCapability(
                    name=c.name, status=c.status, evidence=c.evidence
                )
                for c in payload.capabilities
            ],
            metadata=payload.metadata,
        )
        registry.register(model)
        return model.to_dict()

    @app.post("/registry/models/{model_id}/verify")
    def verify_capability(model_id: str, payload: VerifyRequest) -> dict[str, Any]:
        try:
            registry.mark_verified(
                model_id, payload.capability_name, payload.evidence
            )
        except KeyError:
            raise HTTPException(status_code=404, detail="model not found")
        m = registry.get(model_id)
        return m.to_dict() if m else {}

    @app.post("/registry/select")
    def select(payload: SelectRequest) -> dict[str, Any]:
        constraints = SelectionConstraints(
            min_tps=payload.min_tps,
            min_context_window=payload.min_context_window,
            require_reasoning=payload.require_reasoning,
        )
        m = select_for_task(registry, payload.task_type, constraints)
        if m is None:
            return {"selected": None}
        return {"selected": m.to_dict()}

    @app.post("/registry/rank")
    def rank(payload: SelectRequest) -> dict[str, Any]:
        constraints = SelectionConstraints(
            min_tps=payload.min_tps,
            min_context_window=payload.min_context_window,
            require_reasoning=payload.require_reasoning,
        )
        candidates = rank_for_task(registry, payload.task_type, constraints)
        return {"ranked": [m.to_dict() for m in candidates]}

    return app


def build_default_app() -> FastAPI:
    return build_app()
