"""Stable domain types for the SCC core foundation."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from enum import StrEnum
from typing import Any
from uuid import uuid4


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid4().hex}"


class TaskStatus(StrEnum):
    BACKLOG = "BACKLOG"
    READY = "READY"
    ASSIGNED = "ASSIGNED"
    IN_PROGRESS = "IN_PROGRESS"
    BLOCKED = "BLOCKED"
    WAITING_APPROVAL = "WAITING_APPROVAL"
    WAITING_INPUT = "WAITING_INPUT"
    IN_REVIEW = "IN_REVIEW"
    DONE = "DONE"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class OperationStatus(StrEnum):
    ACCEPTED = "ACCEPTED"
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    WAITING_APPROVAL = "WAITING_APPROVAL"
    WAITING_INPUT = "WAITING_INPUT"
    PAUSE_REQUESTED = "PAUSE_REQUESTED"
    PAUSED = "PAUSED"
    CANCEL_REQUESTED = "CANCEL_REQUESTED"
    CANCELLED = "CANCELLED"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    TIMED_OUT = "TIMED_OUT"
    INTERRUPTED = "INTERRUPTED"
    UNKNOWN = "UNKNOWN"


@dataclass(frozen=True, slots=True)
class Project:
    project_id: str
    name: str
    description: str
    status: str
    created_at: str


@dataclass(frozen=True, slots=True)
class Task:
    task_id: str
    project_id: str
    title: str
    description: str
    status: TaskStatus
    priority: int
    created_at: str


@dataclass(frozen=True, slots=True)
class OperationRequest:
    operation_id: str
    idempotency_key: str
    project_id: str
    task_id: str
    actor_id: str
    action: str
    payload: dict[str, Any]
    payload_digest: str
    created_at: str


@dataclass(frozen=True, slots=True)
class Operation:
    operation_id: str
    idempotency_key: str
    project_id: str
    task_id: str
    actor_id: str
    action: str
    status: OperationStatus
    payload_digest: str
    runtime_name: str | None
    runtime_execution_id: str | None
    created_at: str
    updated_at: str
    error_code: str | None = None


@dataclass(frozen=True, slots=True)
class DomainEvent:
    event_id: str
    aggregate_type: str
    aggregate_id: str
    event_type: str
    occurred_at: str
    payload: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
