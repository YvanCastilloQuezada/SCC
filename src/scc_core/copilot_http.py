"""Composition factory for SCC's principal-scoped Copilot HTTP transport.

Authentication remains the responsibility of trusted upstream middleware.
This module only composes existing SCC services; it does not authenticate
credentials, grant project membership, or enable write/execute tools.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from .api import create_app
from .runtime_observability_provider import RuntimeObservabilityProvider
from .copilot import SCCCopilot, CopilotModel
from .copilot_memory import CopilotMemoryStore, SCCCopilotSessionService
from .identity import AuthenticatedPrincipal
from .project_director import ProjectDirectorStore
from .project_memory import ProjectMemoryStore
from .model_gateway_config import ModelGatewayConfig
from .service import SCCService


def create_copilot_http_app(
    service: SCCService,
    bearer_token: str,
    *,
    model: CopilotModel,
    principal_resolver: Callable[[dict[str, Any]], AuthenticatedPrincipal | None],
    memory: CopilotMemoryStore | None = None,
    director_store: ProjectDirectorStore | None = None,
    project_memory_store: ProjectMemoryStore | None = None,
    runtime_observer=None,
):
    """Build the authenticated SCC HTTP app with persistent Copilot sessions.

    The Copilot memory store must share the canonical SCC SQLite database.
    A file-backed database is required because independent SQLite connections
    to the special ':memory:' database do not share the same database state.

    `principal_resolver` must return an AuthenticatedPrincipal created only
    after successful verification by trusted middleware. Never derive it from
    request headers or JSON fields inside an untrusted application boundary.
    """
    if not isinstance(service, SCCService):
        raise TypeError("service must be an SCCService")
    if not callable(principal_resolver):
        raise TypeError("principal_resolver must be callable")

    database = getattr(service.store, "database", None)
    if not isinstance(database, (str, Path)) or str(database) == ":memory:":
        raise ValueError("Copilot HTTP composition requires a file-backed SCC SQLite database")

    canonical_database = Path(database).expanduser().resolve()
    if memory is None:
        memory = CopilotMemoryStore(canonical_database)
    elif not isinstance(memory, CopilotMemoryStore):
        raise TypeError("memory must be a CopilotMemoryStore")
    else:
        memory_database = Path(memory.database).expanduser().resolve()
        if memory_database != canonical_database:
            raise ValueError("Copilot memory must use the canonical SCC SQLite database")

    copilot = SCCCopilot(
        service=service,
        model=model,
        director_store=director_store,
        project_memory_store=project_memory_store,
    )
    sessions = SCCCopilotSessionService(copilot=copilot, memory=memory)
    if runtime_observer is None:
        runtime_observer = RuntimeObservabilityProvider()

    return create_app(
        service,
        bearer_token,
        copilot_sessions=sessions,
        principal_resolver=principal_resolver,
        runtime_observer=runtime_observer,
    )



def create_copilot_http_app_from_env(
    service: SCCService,
    bearer_token: str,
    *,
    principal_resolver: Callable[[dict[str, Any]], AuthenticatedPrincipal | None],
    memory: CopilotMemoryStore | None = None,
    director_store: ProjectDirectorStore | None = None,
    project_memory_store: ProjectMemoryStore | None = None,
    verify_model: bool = True,
    runtime_observer=None,
):
    """Build the real-model Copilot app from SCC_MODEL_* environment variables.

    When verify_model is true (the default), startup fails closed unless the
    provider responds to GET /models and advertises the exact configured model.
    """
    config = ModelGatewayConfig.from_env()
    model = config.build_model()
    if verify_model:
        model.check_model_available()
    return create_copilot_http_app(
        service,
        bearer_token,
        model=model,
        principal_resolver=principal_resolver,
        memory=memory,
        director_store=director_store,
        project_memory_store=project_memory_store,
        runtime_observer=runtime_observer,
    )
