"""Evidence reconciliation for SCC model discovery.

Combines artifact metadata and live probe observations without upgrading
metadata declarations into runtime verification. Multi-agent orchestration is
reported separately from model architecture/capabilities.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Iterable

VALID_STATUSES = frozenset({
    "verified", "partially_verified", "declared", "unknown",
    "not_tested", "unsupported", "conflict",
})
CAPABILITIES = (
    "chat_completion", "streaming", "tool_calling", "structured_output",
    "reasoning", "vision", "audio_input", "audio_output", "temperature",
    "top_p", "top_k", "repeat_penalty", "seed", "json_schema",
    "parallel_tool_calls",
)


@dataclass(frozen=True)
class Evidence:
    subject: str
    status: str
    method: str
    source: str
    observed_at: str | None = None
    details: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for name in ("subject", "method", "source"):
            value = getattr(self, name)
            if not isinstance(value, str):
                raise TypeError(f"{name} must be a string")
            if not value.strip():
                raise ValueError(f"{name} is required")

        if not isinstance(self.status, str):
            raise TypeError("status must be a string")
        if self.status not in VALID_STATUSES:
            raise ValueError(f"invalid evidence status: {self.status}")

        if self.observed_at is not None and not isinstance(self.observed_at, str):
            raise TypeError("observed_at must be a string or None")

        if not isinstance(self.details, dict):
            raise TypeError("details must be a dictionary")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _rank(status: str) -> int:
    return {
        "unknown": 0,
        "not_tested": 0,
        "declared": 1,
        "partially_verified": 2,
        "verified": 3,
        "unsupported": 3,
        "conflict": 4,
    }[status]


def reconcile_subject(subject: str, observations: Iterable[Evidence]) -> dict[str, Any]:
    items = [e for e in observations if e.subject == subject]
    if not items:
        return {"status": "not_tested", "evidence": []}

    live_methods = {
        "context_probe", "orchestration_probe", "live_probe", "stream_probe",
        "tool_call_probe", "vision_probe", "parameter_probe",
    }
    live = [e for e in items if e.method in live_methods]
    strongest = max(items, key=lambda e: (_rank(e.status), e.observed_at or ""))
    conclusive = {e.status for e in live if e.status in {"verified", "unsupported"}}

    if conclusive == {"verified", "unsupported"}:
        status = "conflict"
    elif live:
        status = strongest.status
    elif any(e.status == "declared" for e in items):
        status = "declared"
    else:
        status = strongest.status

    return {"status": status, "evidence": [e.to_dict() for e in items]}


def build_capability_report(
    model_id: str,
    observations: Iterable[Evidence],
    *,
    artifact: dict[str, Any] | None = None,
    context: dict[str, Any] | None = None,
    performance: dict[str, Any] | None = None,
    orchestration: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if not model_id.strip():
        raise ValueError("model_id is required")

    all_evidence = list(observations)
    capability_evidence = [
        item for item in all_evidence if item.subject in CAPABILITIES
    ]
    architecture_evidence = [
        item for item in all_evidence if item.subject == "architecture"
    ]

    capabilities = {
        name: reconcile_subject(name, capability_evidence)
        for name in CAPABILITIES
    }

    artifact_data = artifact or {}
    architecture = artifact_data.get("architecture", {})
    if not isinstance(architecture, dict):
        architecture = {}

    architecture_type = architecture.get("architecture_type", "unknown")
    if architecture_type not in {"dense", "moe", "unknown"}:
        architecture_type = "unknown"

    orch = orchestration or {"status": "not_tested", "evidence": []}
    if orch.get("status") not in VALID_STATUSES:
        raise ValueError("invalid orchestration status")

    architecture_report = {
        "type": architecture_type,
        "expert_count": architecture.get("expert_count"),
        "experts_per_token": architecture.get("experts_per_token"),
        "evidence_source": artifact_data.get("format", "unknown"),
        "evidence": [item.to_dict() for item in architecture_evidence],
    }

    persisted_evidence_count = sum(
        len(record["evidence"]) for record in capabilities.values()
    ) + len(architecture_report["evidence"])

    return {
        "schema_version": "5.0",
        "model_id": model_id,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "capabilities": capabilities,
        "architecture": architecture_report,
        "context": context or {
            "advertised_window": None,
            "verified_window": None,
            "status": "not_tested",
        },
        "performance": performance or {
            "tokens_per_second": None,
            "time_to_first_token_ms": None,
            "status": "not_tested",
        },
        "runtime_orchestration": {
            "multi_agent": orch,
            "note": "Runtime property; not inferred from model metadata or MoE architecture.",
        },
        "artifact_status": artifact_data.get("status", "not_inspected"),
        "evidence_count": persisted_evidence_count,
    }



def evidence_from_dicts(records: Iterable[dict[str, Any]]) -> list[Evidence]:
    result: list[Evidence] = []

    for index, record in enumerate(records):
        if not isinstance(record, dict):
            raise TypeError(
                f"evidence record at index {index} must be a dictionary"
            )

        required = {"subject", "status", "method", "source"}
        missing = required - record.keys()

        if missing:
            raise ValueError(
                f"evidence record at index {index} is missing: "
                + ", ".join(sorted(missing))
            )

        result.append(Evidence(
            subject=record["subject"],
            status=record["status"],
            method=record["method"],
            source=record["source"],
            observed_at=record.get("observed_at"),
            details=record.get("details", {}),
        ))

    return result
