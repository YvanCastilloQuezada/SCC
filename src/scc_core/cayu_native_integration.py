"""Native local SCC-to-Cayu integration.

SCC owns authorization, policy, budgets and dispatch governance.
Cayu owns durable task execution and artifact publication.
This module only wires the local IPC transport; it starts no process.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any, Callable

from .errors import ValidationError
from .budget_ledger import BudgetLedger
from .project_director import ProjectDirectorStore
from .execution_governance import ExecutionGovernanceStore
from .governed_dispatch import (
    DenyByDefaultExecutionPolicy,
    ExecutionPolicy,
    GovernedDispatchCoordinator,
)
from .cayu_ipc import CayuIPCTransport
from .cayu_evidence_verifier import build_cayu_opportunity_evidence_verifier
from .reconciliation import VerifiedExecutionEvidence
from .runtime import CayuRuntimeAdapter
from .store import SQLiteStore


@dataclass(frozen=True, slots=True)
class NativeCayuSCCIntegration:
    runtime: CayuRuntimeAdapter
    transport: CayuIPCTransport
    dispatch: GovernedDispatchCoordinator
    evidence_verifier: Callable[[dict[str, Any], Any], VerifiedExecutionEvidence]


def build_native_cayu_scc_integration(
    store: SQLiteStore,
    *,
    policy: ExecutionPolicy | None = None,
    governance: ExecutionGovernanceStore | None = None,
    budget: BudgetLedger | None = None,
    director: ProjectDirectorStore | None = None,
    execution_enabled: bool = False,
    socket_path: str | None = None,
    timeout_seconds: float = 15.0,
    worker_id: str = "scc-native-cayu-dispatch",
) -> NativeCayuSCCIntegration:
    """Build SCC's native Cayu IPC runtime without starting Cayu.

    The socket must be created by the separately managed Cayu native gateway.
    No network or filesystem socket connection is attempted during building.
    """
    resolved_socket = (
        socket_path
        if socket_path is not None
        else os.getenv("CAYU_IPC_SOCKET")
    )
    if not isinstance(resolved_socket, str) or not resolved_socket.strip():
        raise ValidationError("CAYU_IPC_SOCKET is required")
    if not os.path.isabs(os.path.expanduser(resolved_socket)):
        raise ValidationError("CAYU_IPC_SOCKET must be an absolute path")
    if not isinstance(worker_id, str) or not worker_id.strip():
        raise ValidationError("worker_id cannot be empty")

    def resolve_runtime_identity(runtime_execution_id: str) -> dict[str, str]:
        operation = store.get_operation_by_runtime_execution_id(runtime_execution_id)
        return {
            "project_id": operation.project_id,
            "operation_id": operation.operation_id,
            "task_id": operation.task_id,
            "actor_id": operation.actor_id,
            "action": operation.action,
            "payload_digest": operation.payload_digest,
        }

    transport = CayuIPCTransport(
        socket_path=os.path.expanduser(resolved_socket),
        timeout_seconds=timeout_seconds,
        identity_resolver=resolve_runtime_identity,
    )
    runtime = CayuRuntimeAdapter(transport)
    evidence_verifier = build_cayu_opportunity_evidence_verifier(
        store=store,
        artifact_reader=transport.read_artifact,
    )
    dispatch = GovernedDispatchCoordinator(
        store=store,
        runtime=runtime,
        governance=governance,
        budget=budget,
        director=director,
        policy=policy or DenyByDefaultExecutionPolicy(),
        execution_enabled=execution_enabled,
        worker_id=worker_id,
    )
    return NativeCayuSCCIntegration(
        runtime=runtime,
        transport=transport,
        dispatch=dispatch,
        evidence_verifier=evidence_verifier,
    )
