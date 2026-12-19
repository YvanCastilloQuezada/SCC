"""SCC Model Registry — API HTTP endurecida."""
from __future__ import annotations

import logging
import os
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from .model_registry import ModelRegistry
from .model_discovery_coordinator import run_model_discovery
from .model_registry_models import ModelCapability, RegisteredModel
from .model_registry_selection import (
    SelectionConstraints,
    rank_for_task,
    select_for_task,
)
from .model_registry_store import validate_model_id

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
logger = logging.getLogger("scc.registry.api")

API_VERSION = "v1"
RATE_LIMIT_WINDOW_S = 60
RATE_LIMIT_MAX_REQUESTS = 600


class CapabilityIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=64)
    status: str = Field(..., pattern="^(declared|inferred|verified)$")
    evidence: str | None = Field(default=None, max_length=4096)


class ModelIn(BaseModel):
    model_id: str = Field(..., min_length=1, max_length=128)
    provider_name: str = Field(..., min_length=1, max_length=128)
    base_url: str = Field(..., min_length=1, max_length=512)
    family: str | None = Field(default=None, max_length=128)
    context_window: int | None = Field(default=None, ge=1)
    max_output_tokens: int | None = Field(default=None, ge=1)
    quantization: str | None = Field(default=None, max_length=64)
    parameters_billion: float | None = Field(default=None, ge=0)
    capabilities: list[CapabilityIn] = []
    metadata: dict[str, Any] = {}


class SelectRequest(BaseModel):
    task_type: str = Field(..., min_length=1, max_length=64)
    min_tps: float | None = Field(default=None, ge=0)
    min_context_window: int | None = Field(default=None, ge=1)
    require_reasoning: bool = False


class VerifyRequest(BaseModel):
    capability_name: str = Field(..., min_length=1, max_length=64)
    evidence: str = Field(..., min_length=1, max_length=4096)


class DiscoverRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    artifact_path: str | None = Field(default=None, min_length=1, max_length=2048)


def build_app(
    db_path: Path | str | None = None,
    *,
    artifact_roots: list[str | Path] | None = None,
) -> FastAPI:
    registry = ModelRegistry(db_path)
    configured_roots = (
        list(artifact_roots)
        if artifact_roots is not None
        else [
            item.strip()
            for item in os.environ.get("SCC_MODEL_ARTIFACT_ROOTS", "").split(os.pathsep)
            if item.strip()
        ]
    )
    app = FastAPI(
        title="SCC Model Registry",
        version="0.2.0",
        description="SCC-owned model catalog. CAYU consumes via HTTP.",
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://127.0.0.1:*", "http://localhost:*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    rate_state: dict[str, list[float]] = defaultdict(list)

    @app.middleware("http")
    async def rate_limit(request: Request, call_next):
        client = request.client.host if request.client else "unknown"
        now = time.time()
        window = rate_state[client]
        window[:] = [t for t in window if now - t < RATE_LIMIT_WINDOW_S]
        if len(window) >= RATE_LIMIT_MAX_REQUESTS:
            logger.warning("rate limit exceeded for %s", client)
            return JSONResponse(status_code=429, content={"detail": "rate limit exceeded"})
        window.append(now)
        return await call_next(request)

    @app.exception_handler(ValueError)
    async def value_error_handler(request: Request, exc: ValueError):
        logger.warning("validation error: %s", exc)
        return JSONResponse(status_code=400, content={"detail": str(exc)})

    @app.get(f"/{API_VERSION}/health")
    def health() -> dict[str, Any]:
        return {"status": "ok", "api_version": API_VERSION, "registry_version": "0.2.0"}

    @app.get(f"/{API_VERSION}/db/health")
    def db_health() -> dict[str, Any]:
        return registry.store.health()

    @app.get(f"/{API_VERSION}/models")
    def list_models() -> list[dict[str, Any]]:
        return [m.to_dict() for m in registry.list()]

    @app.get(f"/{API_VERSION}/models/{{model_id}}")
    def get_model(model_id: str) -> dict[str, Any]:
        try:
            validate_model_id(model_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        m = registry.get(model_id)
        if m is None:
            raise HTTPException(status_code=404, detail="model not found")
        return m.to_dict()

    @app.post(f"/{API_VERSION}/models")
    def register_model(payload: ModelIn) -> dict[str, Any]:
        try:
            validate_model_id(payload.model_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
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
                ModelCapability(name=c.name, status=c.status, evidence=c.evidence)
                for c in payload.capabilities
            ],
            metadata=payload.metadata,
        )
        registry.register(model)
        logger.info("registered model %s", model.model_id)
        return model.to_dict()

    @app.post(f"/{API_VERSION}/models/{{model_id}}/verify")
    def verify_capability(model_id: str, payload: VerifyRequest) -> dict[str, Any]:
        try:
            validate_model_id(model_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        try:
            registry.mark_verified(model_id, payload.capability_name, payload.evidence)
        except KeyError:
            raise HTTPException(status_code=404, detail="model not found")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        logger.info("verified %s for %s", payload.capability_name, model_id)
        m = registry.get(model_id)
        return m.to_dict() if m else {}


    @app.post(f"/{API_VERSION}/models/{{model_id}}/discover")
    def discover_model(
        model_id: str,
        payload: DiscoverRequest | None = None,
    ) -> dict[str, Any]:
        """Run V3-V6 discovery for an already registered model."""
        try:
            validate_model_id(model_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

        try:
            return run_model_discovery(
                registry,
                model_id,
                artifact_path=payload.artifact_path if payload else None,
                allowed_roots=configured_roots,
            )
        except KeyError:
            raise HTTPException(status_code=404, detail="model not found")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        except Exception:
            logger.exception("model discovery failed for %s", model_id)
            raise HTTPException(
                status_code=502,
                detail="model discovery failed; inspect SCC server logs",
            )

    @app.post(f"/{API_VERSION}/select")
    def select(payload: SelectRequest) -> dict[str, Any]:
        constraints = SelectionConstraints(
            min_tps=payload.min_tps,
            min_context_window=payload.min_context_window,
            require_reasoning=payload.require_reasoning,
        )
        result = select_for_task(registry, payload.task_type, constraints)
        if result.selected is None:
            logger.info("no model for task_type=%s", payload.task_type)
            return {"selected": None, "reason": result.reason, "candidates_considered": result.candidates_considered}
        logger.info("selected %s for task_type=%s", result.selected.model_id, payload.task_type)
        return {
            "selected": result.selected.to_dict(),
            "reason": result.reason,
            "candidates_considered": result.candidates_considered,
        }

    @app.post(f"/{API_VERSION}/rank")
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
