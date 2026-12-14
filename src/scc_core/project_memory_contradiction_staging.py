"""Prepare human contradiction-review cases from detector findings.

This service is project-scoped and read-only with respect to source memory.
It stages only explicit detector findings; it never assigns human labels.
Sequential runs are idempotent by exact pair identity.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

from .errors import NotFoundError, ValidationError
from .project_memory import ProjectMemoryStore, ProjectMemoryItem
from .project_memory_candidates import ProjectMemoryCandidateStore, ProjectMemoryCandidate
from .project_memory_contradictions import (
    ProjectMemoryContradictionDetector,
    ProjectMemoryContradictionFinding,
)
from .project_memory_contradiction_review import (
    ContradictionReviewCase,
    ProjectMemoryContradictionReviewQueue,
)
from .project_memory_sources import ProjectMemorySourceStore

_PAGE_SIZE = 100
_MAX_RECORDS = 2_000


@dataclass(frozen=True, slots=True)
class ContradictionStagingResult:
    project_id: str
    findings_count: int
    staged_count: int
    existing_count: int
    case_ids: tuple[str, ...]


class ProjectMemoryContradictionStager:
    """Resolve detector findings to source-backed statements and stage them."""

    def __init__(self, database: str) -> None:
        self.database = database
        self.memory_store = ProjectMemoryStore(database)
        self.source_store = ProjectMemorySourceStore(database)
        self.candidate_store = ProjectMemoryCandidateStore(database)
        self.detector = ProjectMemoryContradictionDetector()
        self.review_queue = ProjectMemoryContradictionReviewQueue(database)

    def _load_candidates(self, project_id: str) -> list[ProjectMemoryCandidate]:
        records: list[ProjectMemoryCandidate] = []
        offset = 0
        while True:
            page = self.candidate_store.list_candidates(
                project_id=project_id, status="PROPOSED",
                limit=_PAGE_SIZE, offset=offset,
            )
            records.extend(page)
            if len(records) > _MAX_RECORDS:
                raise ValidationError(
                    "contradiction staging is limited to 2,000 records per project run"
                )
            if len(page) < _PAGE_SIZE:
                return records
            offset += len(page)

    def _load_memories(self, project_id: str) -> list[ProjectMemoryItem]:
        records: list[ProjectMemoryItem] = []
        offset = 0
        while True:
            page = self.memory_store.search_memory(
                project_id=project_id, limit=_PAGE_SIZE, offset=offset,
            )
            records.extend(page)
            if len(records) > _MAX_RECORDS:
                raise ValidationError(
                    "contradiction staging is limited to 2,000 records per project run"
                )
            if len(page) < _PAGE_SIZE:
                return records
            offset += len(page)

    def _candidate_ref(
        self, *, project_id: str, candidate: ProjectMemoryCandidate,
    ) -> str:
        source = self.source_store.get_source(
            project_id=project_id, source_id=candidate.source_id,
        )
        evidence = self.candidate_store.list_candidate_evidence(
            project_id=project_id, candidate_id=candidate.candidate_id,
        )
        document_evidence = next(
            (item for item in evidence
             if item.coordinate_space == "document_text_chars"),
            None,
        )
        ref = f"{source.source_ref}::scc-candidate:{candidate.candidate_id}"
        if document_evidence is not None:
            ref += (
                f":document-chars:{document_evidence.start_offset}"
                f"-{document_evidence.end_offset}"
            )
        if len(ref) > 2_048:
            raise ValidationError(
                "resolved candidate source reference exceeds 2,048 characters"
            )
        return ref

    def _memory_ref(self, *, project_id: str, memory: ProjectMemoryItem) -> str:
        try:
            source = self.source_store.get_source_for_memory(
                project_id=project_id, memory_id=memory.memory_id,
            )
        except NotFoundError:
            # Legacy/manual memory items may have no source-registry link.
            # Their immutable source_ref remains the available provenance.
            return memory.source_ref
        return source.source_ref

    def _resolve(
        self, *, project_id: str, record_type: str, record_id: str,
        candidates: dict[str, ProjectMemoryCandidate],
        memories: dict[str, ProjectMemoryItem],
    ) -> tuple[str, str, str, str]:
        if record_type == "CANDIDATE":
            record = candidates.get(record_id)
            if record is None:
                raise ValidationError(
                    f"detector candidate {record_id!r} is not in the loaded project scope"
                )
            return (
                record.content, record.category,
                self._candidate_ref(project_id=project_id, candidate=record),
                record.candidate_id,
            )
        if record_type == "MEMORY":
            record = memories.get(record_id)
            if record is None:
                raise ValidationError(
                    f"detector memory {record_id!r} is not in the loaded project scope"
                )
            return (
                record.content, record.category,
                self._memory_ref(project_id=project_id, memory=record),
                record.memory_id,
            )
        raise ValidationError(f"unsupported contradiction finding record type: {record_type}")

    @staticmethod
    def _pair_key(
        *, left_content: str, right_content: str,
        left_category: str, right_category: str,
        left_source_ref: str, right_source_ref: str,
    ) -> tuple[str, ...]:
        # Direction is retained because findings carry stable left/right identity.
        return (
            left_content, right_content, left_category, right_category,
            left_source_ref, right_source_ref,
        )

    def _existing_keys(self, project_id: str) -> set[tuple[str, ...]]:
        keys: set[tuple[str, ...]] = set()
        offset = 0
        while True:
            page = self.review_queue.list_cases(
                project_id=project_id, limit=_PAGE_SIZE, offset=offset,
            )
            for case in page:
                keys.add(self._pair_key(
                    left_content=case.left_content,
                    right_content=case.right_content,
                    left_category=case.left_category,
                    right_category=case.right_category,
                    left_source_ref=case.left_source_ref,
                    right_source_ref=case.right_source_ref,
                ))
            if len(page) < _PAGE_SIZE:
                return keys
            offset += len(page)

    def stage_project(self, *, project_id: str) -> ContradictionStagingResult:
        if not isinstance(project_id, str) or not project_id.strip():
            raise ValidationError("project_id must be a non-empty string")
        project = project_id.strip()
        candidates = self._load_candidates(project)
        memories = self._load_memories(project)
        findings: list[ProjectMemoryContradictionFinding] = self.detector.detect(
            project_id=project, candidates=candidates, memories=memories,
        )
        candidate_index = {item.candidate_id: item for item in candidates}
        memory_index = {item.memory_id: item for item in memories}
        existing = self._existing_keys(project)
        staged = 0
        existing_count = 0
        case_ids: list[str] = []

        for finding in findings:
            left = self._resolve(
                project_id=project, record_type=finding.left_type,
                record_id=finding.left_id, candidates=candidate_index,
                memories=memory_index,
            )
            right = self._resolve(
                project_id=project, record_type=finding.right_type,
                record_id=finding.right_id, candidates=candidate_index,
                memories=memory_index,
            )
            key = self._pair_key(
                left_content=left[0], right_content=right[0],
                left_category=left[1], right_category=right[1],
                left_source_ref=left[2], right_source_ref=right[2],
            )
            if key in existing:
                existing_count += 1
                continue
            identity_payload = json.dumps(
                {
                    "version": "contradiction-review-pair-v1",
                    "project_id": project,
                    "left_content": left[0],
                    "right_content": right[0],
                    "left_category": left[1],
                    "right_category": right[1],
                    "left_source_ref": left[2],
                    "right_source_ref": right[2],
                },
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
            identity_key = hashlib.sha256(identity_payload).hexdigest()
            case, created = self.review_queue.create_case_if_absent(
                project_id=project,
                left_content=left[0], right_content=right[0],
                left_category=left[1], right_category=right[1],
                left_source_ref=left[2], right_source_ref=right[2],
                identity_key=identity_key,
            )
            existing.add(key)
            if created:
                staged += 1
                case_ids.append(case.case_id)
            else:
                existing_count += 1

        return ContradictionStagingResult(
            project_id=project, findings_count=len(findings),
            staged_count=staged, existing_count=existing_count,
            case_ids=tuple(case_ids),
        )
