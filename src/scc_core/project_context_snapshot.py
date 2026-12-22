"""Deterministic, provenance-bearing SCC Project Context Snapshot v1.

This module projects already-governed SCC records into an immutable dispatch
payload. It does not persist a parallel project-memory or task store.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from typing import Any

from .errors import AuthorizationError, ValidationError
from .models import new_id, utc_now
from .project_access import ProjectAccessStore
from .project_director import ProjectDirectorStore
from .project_memory import ProjectMemoryStore
from .project_memory_candidates import ProjectMemoryCandidateStore
from .project_memory_sources import ProjectMemorySourceStore
from .store import SQLiteStore

SNAPSHOT_CONTRACT = "scc.project_context_snapshot"
SNAPSHOT_VERSION = "1.0"
_MAX_CONTEXT_ITEMS = 12
_MAX_CONTEXT_CHARS = 12_000
_MAX_TTL_SECONDS = 3600


def canonical_json(value: dict[str, Any]) -> str:
    try:
        return json.dumps(
            value, ensure_ascii=False, sort_keys=True,
            separators=(",", ":"), allow_nan=False,
        )
    except (TypeError, ValueError):
        raise ValidationError("snapshot values must be finite JSON-compatible data") from None


def snapshot_digest(snapshot: dict[str, Any]) -> str:
    if not isinstance(snapshot, dict):
        raise ValidationError("snapshot must be a JSON object")
    unsigned = {key: value for key, value in snapshot.items() if key != "snapshot_digest"}
    return "sha256:" + hashlib.sha256(canonical_json(unsigned).encode("utf-8")).hexdigest()


def verify_snapshot_digest(snapshot: dict[str, Any]) -> bool:
    supplied = snapshot.get("snapshot_digest")
    return isinstance(supplied, str) and supplied == snapshot_digest(snapshot)


class ProjectContextSnapshotBuilder:
    """Build Snapshot v1 from SCC-owned and explicitly approved records."""

    def __init__(self, database: str):
        self.database = str(database)
        self.core = SQLiteStore(self.database)
        self.director = ProjectDirectorStore(self.database)
        self.access = ProjectAccessStore(self.database)
        # Candidate storage requires both memory and source registries to exist.
        self.memory = ProjectMemoryStore(self.database)
        self.sources = ProjectMemorySourceStore(self.database)
        self.candidates = ProjectMemoryCandidateStore(self.database)

    @staticmethod
    def _required_text(source: dict[str, Any], key: str) -> str:
        value = source.get(key)
        if not isinstance(value, str) or not value.strip():
            raise ValidationError(f"snapshot request is missing {key}")
        if len(value) > 2048:
            raise ValidationError(f"snapshot field {key} is too long")
        return value.strip()

    @staticmethod
    def _string_list(value: Any, field: str, *, max_items: int = 100) -> list[str]:
        if not isinstance(value, list) or len(value) > max_items:
            raise ValidationError(f"{field} must be an array of at most {max_items} strings")
        if any(not isinstance(item, str) or not item.strip() or len(item) > 2048 for item in value):
            raise ValidationError(f"{field} contains an invalid string")
        return [item.strip() for item in value]

    def _accepted_context(self, project_id: str, candidate_ids: list[str]) -> list[dict[str, Any]]:
        if len(candidate_ids) > _MAX_CONTEXT_ITEMS:
            raise ValidationError("baseline references too many accepted memory candidates")
        context_items: list[dict[str, Any]] = []
        used_chars = 0
        for candidate_id in candidate_ids:
            candidate = self.candidates.get_candidate(
                project_id=project_id, candidate_id=candidate_id,
            )
            if candidate.status != "ACCEPTED" or not candidate.memory_id:
                raise AuthorizationError("snapshot memory candidate is not accepted")
            lineage = self.candidates.get_acceptance_lineage(
                project_id=project_id, candidate_id=candidate_id,
            )
            item = self.memory.get_memory(
                project_id=project_id, memory_id=lineage.memory_id,
            )
            if not self.memory.is_current_memory(
                project_id=project_id, memory_id=item.memory_id,
            ):
                raise ValidationError("accepted memory item has been superseded")
            source = self.sources.get_source(
                project_id=project_id, source_id=lineage.source_id,
            )
            if (
                candidate.memory_id != item.memory_id
                or item.project_id != project_id
                or item.source_digest != lineage.source_digest
                or source.content_digest != lineage.source_digest
                or source.source_ref != lineage.source_ref
                or item.source_ref != lineage.source_ref
            ):
                raise ValidationError("accepted memory provenance or digest mismatch")
            record = {
                "context_id": item.memory_id,
                "candidate_id": candidate.candidate_id,
                "kind": item.category.lower(),
                "content": item.content,
                "source_ref": lineage.source_ref,
                "source_id": lineage.source_id,
                "source_digest": lineage.source_digest,
                "source_type": lineage.source_type,
                "validation_status": "ACCEPTED",
                "acceptance_event_seq": lineage.acceptance_event_seq,
                "accepted_at": lineage.accepted_at,
                "source_registered_at": source.registered_at,
            }
            encoded_size = len(canonical_json(record))
            if used_chars + encoded_size > _MAX_CONTEXT_CHARS:
                raise ValidationError("approved project context exceeds the snapshot size budget")
            used_chars += encoded_size
            context_items.append(record)
        return context_items

    def build(
        self,
        *,
        project_id: str,
        objective_id: str,
        plan_id: str,
        task_id: str,
        principal_id: str,
        action: str,
        idempotency_key: str,
        baseline_id: str,
        request_id: str,
        idea: str,
        expires_in_seconds: int = 900,
    ) -> dict[str, Any]:
        for name, value in (
            ("project_id", project_id), ("objective_id", objective_id),
            ("plan_id", plan_id), ("task_id", task_id),
            ("principal_id", principal_id), ("action", action),
            ("idempotency_key", idempotency_key), ("baseline_id", baseline_id),
            ("request_id", request_id),
            ("idea", idea),
        ):
            if not isinstance(value, str) or not value.strip() or len(value) > 4096:
                raise ValidationError(f"{name} must be a non-empty string of at most 4096 characters")
        if action != "opportunity.evaluate":
            raise ValidationError("Snapshot v1 currently supports opportunity.evaluate only")
        if isinstance(expires_in_seconds, bool) or not isinstance(expires_in_seconds, int):
            raise ValidationError("expires_in_seconds must be an integer")
        if not 60 <= expires_in_seconds <= _MAX_TTL_SECONDS:
            raise ValidationError("expires_in_seconds must be between 60 and 3600")

        self.access.require_access(
            project_id=project_id, principal_id=principal_id, minimum_role="EDITOR",
        )
        project = self.core.get_project(project_id)
        task = self.core.get_task(task_id)
        objective = self.director.get_objective(objective_id)
        plan = self.director.get_plan_revision(plan_id)
        if task.project_id != project_id or objective.project_id != project_id:
            raise ValidationError("snapshot task/objective does not belong to the requested project")
        if plan.project_id != project_id or plan.objective_id != objective_id:
            raise ValidationError("snapshot plan/objective does not belong to the requested project")
        if plan.status != "PUBLISHED":
            raise ValidationError("snapshot requires a published immutable plan revision")
        if task_id not in plan.ordered_task_ids:
            raise ValidationError("snapshot task is not included in the published plan")

        baseline = self.director.get_approved_baseline(
            project_id=project_id, baseline_id=baseline_id,
        )
        content = baseline.content
        baseline_candidate_ids = self._string_list(
            content.get("accepted_memory_candidate_ids", []),
            "accepted_memory_candidate_ids", max_items=_MAX_CONTEXT_ITEMS - 1,
        )
        context_items = self._accepted_context(project_id, baseline_candidate_ids)

        prompt_candidate_id = self._required_text(content, "prompt_work_package_candidate_id")
        prompt_source_id = self._required_text(content, "prompt_work_package_source_id")
        if prompt_candidate_id in baseline_candidate_ids:
            raise ValidationError("prompt package candidate must not be duplicated in accepted memory selection")
        prompt_ref = self._required_text(content, "prompt_work_package_ref")
        prompt_digest = self._required_text(content, "prompt_work_package_digest")
        prompt_context = self._accepted_context(project_id, [prompt_candidate_id])
        prompt_candidate = self.candidates.get_candidate(
            project_id=project_id, candidate_id=prompt_candidate_id,
        )
        prompt_lineage = self.candidates.get_acceptance_lineage(
            project_id=project_id, candidate_id=prompt_candidate_id,
        )
        prompt_source = self.sources.get_source(
            project_id=project_id, source_id=prompt_source_id,
        )
        if (
            prompt_candidate.status != "ACCEPTED"
            or prompt_lineage.source_id != prompt_source_id
            or prompt_source.source_ref != prompt_ref
            or prompt_source.content_digest != prompt_digest
            or prompt_lineage.source_digest != prompt_digest
        ):
            raise ValidationError("prompt work package is not registered and accepted at the declared digest")
        context_items.append({
            **prompt_context[0],
            "kind": "prompt_work_package",
            "prompt_work_package_ref": prompt_ref,
            "prompt_work_package_digest": prompt_digest,
        })
        if len(context_items) > _MAX_CONTEXT_ITEMS:
            raise ValidationError("snapshot exceeds the maximum number of accepted context items")

        scope = content.get("scope")
        if not isinstance(scope, dict):
            raise ValidationError("approved baseline scope must be an object")
        budget = content.get("budget")
        if not isinstance(budget, dict):
            raise ValidationError("approved baseline budget must be an object")
        max_tokens = budget.get("max_tokens")
        max_cost = budget.get("max_cost_microunits")
        if type(max_tokens) is not int or max_tokens <= 0:
            raise ValidationError("approved baseline max_tokens must be a positive integer")
        if type(max_cost) is not int or max_cost < 0:
            raise ValidationError("approved baseline max_cost_microunits must be a non-negative integer")
        deadline = budget.get("deadline")
        if not isinstance(deadline, str) or not deadline:
            raise ValidationError("approved baseline budget deadline is required")
        try:
            deadline_dt = datetime.fromisoformat(deadline.replace("Z", "+00:00"))
        except ValueError:
            raise ValidationError("approved baseline budget deadline must be RFC3339") from None
        now = datetime.now(timezone.utc)
        if deadline_dt.tzinfo is None or deadline_dt.utcoffset() is None:
            raise ValidationError("approved project budget deadline must include a timezone")
        expiry = min(now + timedelta(seconds=expires_in_seconds), deadline_dt.astimezone(timezone.utc))
        if expiry <= now:
            raise ValidationError("approved project budget deadline has expired")

        required_lists = (
            "requirements", "constraints", "assumptions", "unknowns",
            "risks", "dependencies", "agent_role_requirements",
            "acceptance_criteria",
        )
        for field in required_lists:
            if not isinstance(content.get(field), list):
                raise ValidationError(f"approved baseline {field} must be an array")

        created_at = utc_now()
        snapshot: dict[str, Any] = {
            "contract": SNAPSHOT_CONTRACT,
            "contract_version": SNAPSHOT_VERSION,
            "snapshot_id": new_id("pcs"),
            "created_at": created_at,
            "expires_at": expiry.isoformat(timespec="microseconds"),
            "project": {
                "project_id": project.project_id,
                "project_name": project.name,
                "baseline_id": baseline.baseline_id,
                "baseline_revision": baseline.revision,
                "baseline_digest": baseline.content_digest,
                "objective_id": objective.objective_id,
                "plan_id": plan.plan_id,
                "plan_revision": plan.revision,
            },
            "request": {
                "request_id": request_id.strip(),
                "project_id": project_id,
                "task_id": task_id,
                "principal_id": principal_id,
                "action": action,
                "idempotency_key": idempotency_key.strip(),
                "baseline_approval_ref": baseline.approval_ref,
            },
            "scope": {
                **scope,
                "route": content["route"],
                "stage_id": content["stage_id"],
            },
            "goal": {
                "statement": content["goal"],
                "idea": idea.strip(),
                "requirements": content["requirements"],
                "constraints": content["constraints"],
                "assumptions": content["assumptions"],
                "unknowns": content["unknowns"],
                "risks": content["risks"],
                "dependencies": content["dependencies"],
            },
            "context_items": context_items,
            "team": {
                "required_roles": content["agent_role_requirements"],
                "selection_policy_ref": content.get("selection_policy_ref"),
            },
            "prompt_package": {
                "prompt_ref": prompt_ref,
                "prompt_digest": prompt_digest,
                "candidate_id": prompt_candidate_id,
                "source_id": prompt_source_id,
            },
            "acceptance": {
                "criteria": content["acceptance_criteria"],
                "required_evidence": content.get("required_evidence", []),
                "review_roles": content.get("review_roles", []),
            },
            "budget": {
                "max_tokens": max_tokens,
                "max_cost_microunits": max_cost,
                "deadline": deadline,
            },
            "authorization": {
                "authorization_ref": baseline.approval_ref,
                "baseline_approval_ref": baseline.approval_ref,
                "baseline_approved_by": baseline.approved_by,
                "baseline_approved_at": baseline.approved_at,
                "policy_version": content.get("policy_version"),
                "status": "REFERENCE_ONLY",
                "decision": "EVALUATED_BY_GOVERNED_DISPATCH",
            },
        }
        snapshot["snapshot_digest"] = snapshot_digest(snapshot)
        if not verify_snapshot_digest(snapshot):
            raise RuntimeError("newly constructed Project Context Snapshot failed its digest check")
        return snapshot
