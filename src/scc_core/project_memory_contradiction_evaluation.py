"""Reproducible, transparent evaluation for the explicit-polarity detector."""
from __future__ import annotations

import argparse
import json
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Iterable

from .project_memory_contradictions import ProjectMemoryContradictionDetector

_LABELS = ("CONFLICT", "NO_CONFLICT", "ABSTAIN")
_REQUIRED = {
    "case_id", "left_content", "right_content",
    "left_category", "right_category", "expected",
}


@dataclass(frozen=True, slots=True)
class ContradictionEvaluationCaseResult:
    case_id: str
    expected: str
    actual: str
    left_content: str
    right_content: str
    left_category: str
    right_category: str
    source_ref: str | None = None
    left_source_ref: str | None = None
    right_source_ref: str | None = None
    reviewer: str | None = None
    reviewed_at: str | None = None
    annotation_rationale: str | None = None


@dataclass(frozen=True, slots=True)
class ContradictionEvaluationReport:
    evaluator_version: str
    corpus_version: str
    detector_version: str
    total_cases: int
    confusion_matrix: dict[str, dict[str, int]]
    tp: int
    fp: int
    fn: int
    tn: int
    precision: float | None
    recall: float | None
    specificity: float | None
    f1: float | None
    decided_cases: int
    coverage: float
    abstentions: int
    conflict_abstentions: int
    no_conflict_abstentions: int
    gold_abstain_cases: int
    cases: tuple[ContradictionEvaluationCaseResult, ...]

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


def validate_human_reviewed_corpus(payload: object) -> None:
    """Reject corpora lacking complete, syntactically valid review provenance.

    This validates metadata completeness only; it cannot prove reviewer identity,
    source authenticity, or the correctness of a human label.
    """
    if not isinstance(payload, dict):
        raise ValueError("corpus must be a JSON object")
    cases = payload.get("cases")
    if not isinstance(cases, list) or not cases:
        raise ValueError("human-reviewed corpus must contain a non-empty cases array")
    required = ("left_source_ref", "right_source_ref", "reviewer", "reviewed_at", "annotation_rationale")
    for index, case in enumerate(cases):
        if not isinstance(case, dict):
            raise ValueError(f"case {index} must be an object")
        case_id = case.get("case_id", str(index))
        for field in required:
            value = case.get(field)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(
                    f"case {case_id} is missing required human-review field: {field}"
                )
        timestamp = case["reviewed_at"]
        try:
            parsed_timestamp = datetime.fromisoformat(
                timestamp[:-1] + "+00:00" if timestamp.endswith("Z") else timestamp
            )
            if parsed_timestamp.tzinfo is None or parsed_timestamp.utcoffset() is None:
                raise ValueError("review timestamp must include a timezone offset")
        except ValueError as exc:
            raise ValueError(
                f"case {case_id} has an invalid reviewed_at ISO 8601 timestamp"
            ) from exc


class ProjectMemoryContradictionEvaluator:
    """Evaluate labeled pairs without changing memory or candidate state.

    Binary metrics are conditional on the detector making a decision.
    Abstentions are reported separately and never counted as true negatives.
    """

    VERSION = "contradiction-evaluator-v1"

    def __init__(self, detector: ProjectMemoryContradictionDetector | None = None):
        self.detector = detector or ProjectMemoryContradictionDetector()

    def evaluate(
        self, *, cases: Iterable[dict[str, object]], corpus_version: str,
    ) -> ContradictionEvaluationReport:
        if not isinstance(corpus_version, str) or not corpus_version.strip():
            raise ValueError("corpus_version must be a non-empty string")

        results: list[ContradictionEvaluationCaseResult] = []
        seen_ids: set[str] = set()
        matrix = {expected: {actual: 0 for actual in _LABELS} for expected in _LABELS}

        for index, case in enumerate(cases):
            if not isinstance(case, dict) or not _REQUIRED.issubset(case):
                raise ValueError(f"case {index} is missing required fields")
            case_id = case["case_id"]
            if not isinstance(case_id, str) or not case_id.strip():
                raise ValueError(f"case {index} has an invalid case_id")
            if case_id in seen_ids:
                raise ValueError(f"duplicate case_id: {case_id}")
            seen_ids.add(case_id)

            expected = case["expected"]
            if expected not in _LABELS:
                raise ValueError(f"case {case_id} has an unsupported expected label")
            text_fields = (
                "left_content", "right_content", "left_category", "right_category"
            )
            if any(not isinstance(case[field], str) for field in text_fields):
                raise ValueError(f"case {case_id} contains a non-text field")

            actual = self.detector.classify_pair(
                left_content=case["left_content"],
                right_content=case["right_content"],
                left_category=case["left_category"],
                right_category=case["right_category"],
            )
            matrix[expected][actual] += 1
            annotation_fields = (
                "source_ref", "left_source_ref", "right_source_ref",
                "reviewer", "reviewed_at", "annotation_rationale"
            )
            for field in annotation_fields:
                value = case.get(field)
                if value is not None and (
                    not isinstance(value, str) or not value.strip()
                ):
                    raise ValueError(
                        f"case {case_id} has an invalid optional field: {field}"
                    )
            results.append(ContradictionEvaluationCaseResult(
                case_id=case_id, expected=expected, actual=actual,
                left_content=case["left_content"],
                right_content=case["right_content"],
                left_category=case["left_category"],
                right_category=case["right_category"],
                source_ref=case.get("source_ref"),
                left_source_ref=case.get("left_source_ref"),
                right_source_ref=case.get("right_source_ref"),
                reviewer=case.get("reviewer"),
                reviewed_at=case.get("reviewed_at"),
                annotation_rationale=case.get("annotation_rationale"),
            ))

        tp = matrix["CONFLICT"]["CONFLICT"]
        fp = matrix["NO_CONFLICT"]["CONFLICT"]
        fn = matrix["CONFLICT"]["NO_CONFLICT"]
        tn = matrix["NO_CONFLICT"]["NO_CONFLICT"]
        decided = tp + fp + fn + tn
        evaluable_gold_cases = sum(matrix[label][actual] for label in ("CONFLICT", "NO_CONFLICT") for actual in _LABELS)
        precision = tp / (tp + fp) if tp + fp else None
        recall = tp / (tp + fn) if tp + fn else None
        specificity = tn / (tn + fp) if tn + fp else None
        f1 = (
            2 * precision * recall / (precision + recall)
            if precision is not None and recall is not None
            and precision + recall > 0 else None
        )
        total = len(results)
        abstentions = matrix["CONFLICT"]["ABSTAIN"] + matrix["NO_CONFLICT"]["ABSTAIN"]
        return ContradictionEvaluationReport(
            evaluator_version=self.VERSION,
            corpus_version=corpus_version.strip(),
            detector_version=self.detector.VERSION,
            total_cases=total,
            confusion_matrix=matrix,
            tp=tp, fp=fp, fn=fn, tn=tn,
            precision=precision, recall=recall,
            specificity=specificity, f1=f1,
            decided_cases=decided,
            coverage=decided / evaluable_gold_cases if evaluable_gold_cases else 0.0,
            abstentions=abstentions,
            conflict_abstentions=matrix["CONFLICT"]["ABSTAIN"],
            no_conflict_abstentions=matrix["NO_CONFLICT"]["ABSTAIN"],
            gold_abstain_cases=sum(matrix["ABSTAIN"].values()),
            cases=tuple(results),
        )


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Evaluate the SCC explicit-polarity contradiction detector."
    )
    parser.add_argument("corpus", type=Path, help="Versioned JSON corpus path")
    parser.add_argument(
        "--require-human-review", action="store_true",
        help="Require both source references, reviewer, timezone-aware ISO 8601 date, and rationale on every case",
    )
    args = parser.parse_args()
    payload = json.loads(args.corpus.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or not isinstance(payload.get("cases"), list):
        parser.error("corpus must be a JSON object containing a cases array")
    try:
        if args.require_human_review:
            validate_human_reviewed_corpus(payload)
        report = ProjectMemoryContradictionEvaluator().evaluate(
            cases=payload["cases"], corpus_version=payload.get("corpus_version")
        )
    except ValueError as exc:
        parser.error(str(exc))
    print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    main()
