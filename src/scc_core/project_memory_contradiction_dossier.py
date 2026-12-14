"""Read-only reconstruction of contradiction provenance dossiers.

The dossier reports only persisted, project-scoped relationships. Missing or
inconsistent links are exposed as statuses; no lineage is inferred or written.
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .errors import NotFoundError, ValidationError


_REQUIRED_TABLES = frozenset({
    "project_contradiction_review_cases",
    "project_contradiction_review_events",
    "project_contradiction_case_evidence",
    "project_memory_sources",
    "project_contradiction_evidence_lineage",
    "project_contradiction_memory_acceptance_lineage",
    "project_memory_ingestion_runs",
    "project_memory_candidates",
    "project_memory_candidate_evidence",
    "project_memory_candidate_events",
    "project_memory_candidate_acceptance_lineage",
    "project_memory_items",
})


@dataclass(frozen=True, slots=True)
class ContradictionDossier:
    """Frozen result container for one contradiction case."""

    project_id: str
    case_id: str
    case: dict[str, Any]
    sides: tuple[dict[str, Any], ...]
    review_events: tuple[dict[str, Any], ...]
    timeline: tuple[dict[str, Any], ...]
    review_status: str
    completeness: str


class ProjectMemoryContradictionDossier:
    """Build a deterministic, read-only provenance dossier from SQLite."""

    VERSION = "contradiction-dossier-v1"

    def __init__(self, database: str | Path) -> None:
        self.database = str(database)
        if self.database == ":memory:":
            raise ValidationError("contradiction dossier requires a file-backed SQLite database")

    def _connect_readonly(self) -> sqlite3.Connection:
        path = Path(self.database).expanduser().resolve()
        if not path.is_file():
            raise NotFoundError("SCC database file not found")
        conn = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA query_only=ON")
        conn.execute("PRAGMA busy_timeout=10000")
        return conn

    @staticmethod
    def _dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
        return dict(row) if row is not None else None

    def get_dossier(self, *, project_id: str, case_id: str) -> ContradictionDossier:
        if not isinstance(project_id, str) or not project_id.strip():
            raise ValidationError("project_id must be a non-empty string")
        if not isinstance(case_id, str) or not case_id.strip():
            raise ValidationError("case_id must be a non-empty string")
        project, case_key = project_id.strip(), case_id.strip()

        with closing(self._connect_readonly()) as conn:
            conn.execute("BEGIN")
            tables = {
                row["name"] for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
            missing_tables = sorted(_REQUIRED_TABLES - tables)
            if missing_tables:
                raise RuntimeError(
                    "SCC provenance schema is incomplete: " + ", ".join(missing_tables)
                )

            case_row = conn.execute(
                """SELECT * FROM project_contradiction_review_cases
                   WHERE project_id=? AND case_id=?""",
                (project, case_key),
            ).fetchone()
            if case_row is None:
                raise NotFoundError("Contradiction review case not found in project")

            event_rows = conn.execute(
                """SELECT event_seq,event_type,occurred_at,expected_label,
                          reviewer,annotation_rationale
                   FROM project_contradiction_review_events
                   WHERE project_id=? AND case_id=?
                   ORDER BY event_seq""",
                (project, case_key),
            ).fetchall()
            events = tuple(dict(row) for row in event_rows)
            latest = events[-1] if events else None
            review_status = (
                latest["event_type"] if latest is not None else "MISSING"
            )

            evidence_rows = conn.execute(
                """SELECT * FROM project_contradiction_case_evidence
                   WHERE project_id=? AND case_id=? ORDER BY
                     CASE side WHEN 'LEFT' THEN 0 ELSE 1 END""",
                (project, case_key),
            ).fetchall()

            sides = []
            for side in ("LEFT", "RIGHT"):
                evidence = next((row for row in evidence_rows if row["side"] == side), None)
                statement_key = "left_content" if side == "LEFT" else "right_content"
                category_key = "left_category" if side == "LEFT" else "right_category"
                ref_key = "left_source_ref" if side == "LEFT" else "right_source_ref"
                side_data: dict[str, Any] = {
                    "side": side,
                    "statement": case_row[statement_key],
                    "category": case_row[category_key],
                    "case_source_ref": case_row[ref_key],
                    "evidence": self._dict(evidence),
                    "evidence_status": "RESOLVED" if evidence is not None else "MISSING",
                    "source_revision": None,
                    "source_revision_status": "MISSING",
                    "candidate": None,
                    "candidate_status": "NOT_APPLICABLE",
                    "ingestion": None,
                    "ingestion_status": "NOT_APPLICABLE",
                    "extraction_evidence": None,
                    "acceptance": None,
                    "acceptance_status": "NOT_APPLICABLE",
                    "memory": None,
                }
                if evidence is None:
                    sides.append(side_data)
                    continue

                if evidence["provenance_status"] == "LEGACY_UNRESOLVED":
                    side_data["source_revision_status"] = "LEGACY_UNRESOLVED"
                elif evidence["source_id"] is None or evidence["content_digest"] is None:
                    side_data["source_revision_status"] = "MISSING"
                else:
                    source = conn.execute(
                        """SELECT * FROM project_memory_sources
                           WHERE project_id=? AND source_id=?""",
                        (project, evidence["source_id"]),
                    ).fetchone()
                    if source is None:
                        side_data["source_revision_status"] = "MISSING"
                    elif (
                        source["content_digest"] != evidence["content_digest"]
                        or source["source_ref"] != evidence["source_ref"]
                    ):
                        side_data["source_revision_status"] = "MISSING"
                        side_data["source_revision_error"] = "SOURCE_REVISION_MISMATCH"
                    else:
                        side_data["source_revision_status"] = "RESOLVED"
                        side_data["source_revision"] = dict(source)

                if (
                    evidence["coordinate_space"] is not None
                    and evidence["start_offset"] is not None
                    and evidence["end_offset"] is not None
                    and evidence["evidence_text"] is not None
                ):
                    coordinates_valid = (
                        evidence["start_offset"] >= 0
                        and evidence["end_offset"] >= evidence["start_offset"]
                        and evidence["end_offset"] - evidence["start_offset"]
                            == len(evidence["evidence_text"])
                    )
                    side_data["coordinates_status"] = (
                        "RESOLVED" if coordinates_valid else "MISSING"
                    )
                else:
                    side_data["coordinates_status"] = "MISSING"

                candidate_lineage = conn.execute(
                    """SELECT l.*, r.source_id AS receipt_source_id,
                              r.source_ref AS receipt_source_ref,
                              r.content_digest AS receipt_digest,
                              r.media_type AS receipt_media_type,
                              r.completed_at AS ingestion_completed_at,
                              c.category AS candidate_category,
                              c.content AS candidate_content,
                              c.created_at AS candidate_created_at
                       FROM project_contradiction_evidence_lineage AS l
                       JOIN project_memory_ingestion_runs AS r
                         ON r.project_id=l.project_id AND r.ingestion_id=l.ingestion_id
                       JOIN project_memory_candidates AS c
                         ON c.project_id=l.project_id AND c.candidate_id=l.record_id
                       WHERE l.project_id=? AND l.evidence_id=?
                         AND l.record_type='CANDIDATE'
                       ORDER BY l.recorded_at,l.lineage_id""",
                    (project, evidence["evidence_id"]),
                ).fetchall()
                memory_lineage = conn.execute(
                    """SELECT l.*, a.acceptance_event_seq,a.accepted_at,
                              a.source_ref AS accepted_source_ref,
                              a.source_digest AS accepted_source_digest,
                              a.source_type AS accepted_source_type,
                              c.category AS candidate_category,
                              c.content AS candidate_content,
                              c.created_at AS candidate_created_at
                       FROM project_contradiction_memory_acceptance_lineage AS l
                       JOIN project_memory_candidate_acceptance_lineage AS a
                         ON a.lineage_id=l.acceptance_lineage_id
                        AND a.project_id=l.project_id
                       JOIN project_memory_candidates AS c
                         ON c.project_id=l.project_id AND c.candidate_id=l.candidate_id
                       WHERE l.project_id=? AND l.evidence_id=?
                       ORDER BY l.recorded_at,l.lineage_id""",
                    (project, evidence["evidence_id"]),
                ).fetchall()

                if candidate_lineage:
                    lineage = candidate_lineage[0]
                    candidate = {
                        "candidate_id": lineage["record_id"],
                        "category": lineage["candidate_category"],
                        "content": lineage["candidate_content"],
                        "created_at": lineage["candidate_created_at"],
                        "lineage": {
                            key: lineage[key] for key in (
                                "lineage_id","record_type","record_id","recorded_at",
                                "rule_id","extractor_version",
                            )
                        },
                    }
                    side_data["candidate"] = candidate
                    side_data["candidate_status"] = "RESOLVED"
                    receipt_matches = (
                        lineage["receipt_source_id"] == evidence["source_id"]
                        and lineage["receipt_source_ref"] == evidence["source_ref"]
                        and lineage["receipt_digest"] == evidence["content_digest"]
                    )
                    side_data["ingestion_status"] = (
                        "RESOLVED" if receipt_matches else "MISSING"
                    )
                    side_data["ingestion"] = {
                        "ingestion_id": lineage["ingestion_id"],
                        "pipeline_version": lineage["pipeline_version"],
                        "source_id": lineage["receipt_source_id"],
                        "source_ref": lineage["receipt_source_ref"],
                        "content_digest": lineage["receipt_digest"],
                        "media_type": lineage["receipt_media_type"],
                        "completed_at": lineage["ingestion_completed_at"],
                    }
                    extraction = conn.execute(
                        """SELECT evidence_id,rule_id,extractor_version,
                                  coordinate_space,start_offset,end_offset,
                                  evidence_text,created_at
                           FROM project_memory_candidate_evidence
                           WHERE project_id=? AND candidate_id=?
                           ORDER BY created_at,evidence_id""",
                        (project, lineage["record_id"]),
                    ).fetchall()
                    side_data["extraction_evidence"] = [dict(row) for row in extraction]
                elif memory_lineage:
                    lineage = memory_lineage[0]
                    side_data["candidate"] = {
                        "candidate_id": lineage["candidate_id"],
                        "category": lineage["candidate_category"],
                        "content": lineage["candidate_content"],
                        "created_at": lineage["candidate_created_at"],
                    }
                    side_data["candidate_status"] = "RESOLVED"
                    memory = conn.execute(
                        """SELECT * FROM project_memory_items
                           WHERE project_id=? AND memory_id=?""",
                        (project, lineage["memory_id"]),
                    ).fetchone()
                    side_data["memory"] = self._dict(memory)
                    extraction = conn.execute(
                        """SELECT evidence_id,rule_id,extractor_version,
                                  coordinate_space,start_offset,end_offset,
                                  evidence_text,created_at
                           FROM project_memory_candidate_evidence
                           WHERE project_id=? AND candidate_id=?
                           ORDER BY created_at,evidence_id""",
                        (project, lineage["candidate_id"]),
                    ).fetchall()
                    side_data["extraction_evidence"] = [dict(row) for row in extraction]
                    acceptance_event = conn.execute(
                        """SELECT event_seq,event_type,occurred_at,memory_id,review_note
                           FROM project_memory_candidate_events
                           WHERE project_id=? AND candidate_id=? AND event_seq=?""",
                        (project, lineage["candidate_id"], lineage["acceptance_event_seq"]),
                    ).fetchone()
                    side_data["acceptance"] = {
                        "lineage_id": lineage["acceptance_lineage_id"],
                        "memory_id": lineage["memory_id"],
                        "candidate_id": lineage["candidate_id"],
                        "source_id": lineage["source_id"],
                        "source_digest": lineage["source_digest"],
                        "recorded_at": lineage["recorded_at"],
                        "accepted_at": lineage["accepted_at"],
                        "acceptance_event_seq": lineage["acceptance_event_seq"],
                        "human_decision": dict(acceptance_event) if acceptance_event else None,
                    }
                    acceptance_matches = (
                        lineage["source_id"] == evidence["source_id"]
                        and lineage["source_digest"] == evidence["content_digest"]
                        and memory is not None
                        and acceptance_event is not None
                    )
                    side_data["acceptance_status"] = (
                        "RESOLVED" if acceptance_matches else "MISSING"
                    )
                    side_data["ingestion_status"] = "NOT_APPLICABLE"
                else:
                    side_data["candidate_status"] = (
                        "LEGACY_UNRESOLVED"
                        if evidence["provenance_status"] == "LEGACY_UNRESOLVED"
                        else "MISSING"
                    )
                    side_data["acceptance_status"] = (
                        "LEGACY_UNRESOLVED"
                        if evidence["provenance_status"] == "LEGACY_UNRESOLVED"
                        else "MISSING"
                    )

                sides.append(side_data)

            # A dossier is complete only when both sides, their source revisions,
            # and the final review event are explicitly represented.
            required_ok = (
                len(sides) == 2
                and all(
                    item["evidence_status"] == "RESOLVED"
                    and item["source_revision_status"] == "RESOLVED"
                    and item["candidate_status"] == "RESOLVED"
                    and (
                        item["ingestion_status"] == "RESOLVED"
                        or item["acceptance_status"] == "RESOLVED"
                    )
                    for item in sides
                )
                and review_status in {"PENDING_REVIEW", "REVIEWED"}
            )
            completeness = "RESOLVED" if required_ok else "PARTIAL"
            conn.commit()

        timeline: list[dict[str, Any]] = []
        for event in events:
            timeline.append({
                "event_type": event["event_type"],
                "occurred_at": event["occurred_at"],
                "side": None,
                "details": {
                    "expected_label": event["expected_label"],
                    "reviewer": event["reviewer"],
                    "annotation_rationale": event["annotation_rationale"],
                },
            })
        for side in sides:
            side_name = side["side"]
            candidate = side.get("candidate")
            if candidate and candidate.get("created_at"):
                timeline.append({
                    "event_type": "CANDIDATE_RECORDED",
                    "occurred_at": candidate["created_at"],
                    "side": side_name,
                    "details": {"candidate_id": candidate.get("candidate_id")},
                })
            ingestion = side.get("ingestion")
            if ingestion and ingestion.get("completed_at"):
                timeline.append({
                    "event_type": "INGESTION_COMPLETED",
                    "occurred_at": ingestion["completed_at"],
                    "side": side_name,
                    "details": {
                        "ingestion_id": ingestion.get("ingestion_id"),
                        "pipeline_version": ingestion.get("pipeline_version"),
                    },
                })
            acceptance = side.get("acceptance")
            if acceptance and acceptance.get("accepted_at"):
                timeline.append({
                    "event_type": "MEMORY_ACCEPTED",
                    "occurred_at": acceptance["accepted_at"],
                    "side": side_name,
                    "details": {
                        "memory_id": acceptance.get("memory_id"),
                        "candidate_id": acceptance.get("candidate_id"),
                    },
                })

        def timeline_key(item: dict[str, Any]):
            raw = item["occurred_at"]
            try:
                parsed = datetime.fromisoformat(
                    raw[:-1] + "+00:00" if raw.endswith("Z") else raw
                )
                if parsed.tzinfo is None or parsed.utcoffset() is None:
                    raise ValueError("timezone offset required")
                return (parsed.astimezone(timezone.utc), item["event_type"], item["side"] or "")
            except (TypeError, ValueError):
                return (datetime.max.replace(tzinfo=timezone.utc), item["event_type"], item["side"] or "")

        timeline.sort(key=timeline_key)
        return ContradictionDossier(
            project_id=project,
            case_id=case_key,
            case=dict(case_row),
            sides=tuple(sides),
            review_events=events,
            timeline=tuple(timeline),
            review_status=review_status,
            completeness=completeness,
        )
