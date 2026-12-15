"""Explicit SCC-to-Cayu runtime wiring.

This module constructs adapters only. It never starts Cayu's API or workers.
Execution remains disabled unless the caller opts in and injects a real policy.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any

from .errors import ValidationError
from .governed_dispatch import (
    DenyByDefaultExecutionPolicy,
    ExecutionPolicy,
    GovernedDispatchCoordinator,
)
from .runtime import CayuHTTPTransport, CayuRuntimeAdapter
from .store import SQLiteStore


@dataclass(frozen=True, slots=True)
class CayuSCCIntegration:
    runtime: CayuRuntimeAdapter
    dispatch: GovernedDispatchCoordinator


def build_cayu_scc_integration(
    store: SQLiteStore,
    *,
    policy: ExecutionPolicy | None = None,
    execution_enabled: bool = False,
    base_url: str | None = None,
    bearer_token: str | None = None,
    basic_username: str | None = None,
    basic_password: str | None = None,
    auth_mode: str | None = None,
    task_type: str | None = None,
    api_prefix: str = "/api",
    timeout_seconds: float = 15.0,
    worker_id: str = "scc-cayu-dispatch",
) -> CayuSCCIntegration:
    """Build the real Cayu HTTP adapter and SCC governed dispatcher.

    Configuration defaults to CAYU_BASE_URL, BasicAuth credentials and
    CAYU_SCC_TASK_TYPE. Bearer authentication remains explicitly selectable.
    No network call is made during construction.
    """
    resolved_url = base_url if base_url is not None else os.getenv("CAYU_BASE_URL")
    resolved_token = bearer_token if bearer_token is not None else os.getenv("CAYU_OPERATOR_TOKEN")
    resolved_user = basic_username if basic_username is not None else os.getenv("CAYU_SERVER_USERNAME")
    resolved_password = basic_password if basic_password is not None else os.getenv("CAYU_SERVER_PASSWORD")
    configured_mode = auth_mode or os.getenv("CAYU_AUTH_MODE")
    if configured_mode is None:
        configured_mode = "basic" if resolved_user and resolved_password else "bearer"
    resolved_mode = configured_mode.strip().lower()
    resolved_type = task_type if task_type is not None else os.getenv("CAYU_SCC_TASK_TYPE", "scc.execute")
    if not isinstance(resolved_url, str) or not resolved_url.strip():
        raise ValidationError("CAYU_BASE_URL is required")
    if resolved_mode not in {"bearer", "basic"}:
        raise ValidationError("CAYU_AUTH_MODE must be 'bearer' or 'basic'")
    if resolved_mode == "bearer" and (not isinstance(resolved_token, str) or not resolved_token.strip()):
        raise ValidationError("CAYU_OPERATOR_TOKEN is required for bearer authentication")
    if resolved_mode == "basic" and (
        not isinstance(resolved_user, str) or not resolved_user.strip()
        or not isinstance(resolved_password, str) or not resolved_password.strip()
    ):
        raise ValidationError("CAYU_SERVER_USERNAME and CAYU_SERVER_PASSWORD are required for basic authentication")
    if not isinstance(resolved_type, str) or not resolved_type.strip():
        raise ValidationError("CAYU_SCC_TASK_TYPE is required")

    transport = CayuHTTPTransport(
        base_url=resolved_url,
        bearer_token=resolved_token if resolved_mode == "bearer" else None,
        basic_username=resolved_user if resolved_mode == "basic" else None,
        basic_password=resolved_password if resolved_mode == "basic" else None,
        task_type=resolved_type,
        api_prefix=api_prefix,
        timeout_seconds=timeout_seconds,
    )
    runtime = CayuRuntimeAdapter(transport)
    dispatcher = GovernedDispatchCoordinator(
        store=store,
        runtime=runtime,
        policy=policy or DenyByDefaultExecutionPolicy(),
        execution_enabled=execution_enabled,
        worker_id=worker_id,
    )
    return CayuSCCIntegration(runtime=runtime, dispatch=dispatcher)
