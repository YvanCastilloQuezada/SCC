# Contradiction corpus annotation protocol

## Purpose

This protocol governs human-labeled pairs used to evaluate
`ProjectMemoryContradictionDetector`. It does not authorize memory changes,
candidate acceptance, or automated decisions.

## Required fields per case

- `case_id`: stable, unique identifier.
- `left_content`, `right_content`: exact statements being compared.
- `left_category`, `right_category`: original SCC categories.
- `expected`: human gold label: `CONFLICT`, `NO_CONFLICT`, or `ABSTAIN`.

## Provenance fields

- `left_source_ref`, `right_source_ref`: separate non-secret references to the exact
  source document and location for each statement. Do not put credentials, personal
  data, or confidential source text here.
- `source_ref`: optional legacy/general pair reference; it does not replace either
  per-statement reference for strict human-reviewed admission.
- `reviewer`: human reviewer identifier or role.
- `reviewed_at`: review timestamp in ISO 8601 format.
- `annotation_rationale`: concise explanation of the label and scope.

The evaluator preserves these fields in each case result. Strict admission requires
both statement references, reviewer, timestamp, and rationale on every case. The
strict check validates completeness and timestamp syntax; it does not authenticate
reviewers or verify source documents.

## Labeling rules

- `CONFLICT`: statements assert incompatible polarity for the same proposition
  within the same project and applicable scope.
- `NO_CONFLICT`: statements are compatible, concern different propositions,
  or have different categories under the current detector contract.
- `ABSTAIN`: the reviewer cannot confidently determine compatibility because
  scope, quotation, time, condition, reference, or meaning is ambiguous.

Do not label a pair `NO_CONFLICT` merely because the detector does not flag it.
Gold labels are independent human judgments.

## Review controls

1. Preserve the source statements verbatim.
2. Record enough source location information to reproduce the comparison.
3. Have a second reviewer adjudicate disputed or ambiguous cases.
4. Keep synthetic test cases separate from real reviewed cases.
5. Version every corpus change; never silently relabel an existing version.
6. Do not expose confidential source content in a public repository. Use
   approved redaction or an access-controlled corpus.

## Corpus example

```json
{
  "case_id": "real-pair-0001",
  "left_content": "Exact statement A",
  "right_content": "Exact statement B",
  "left_category": "FACT",
  "right_category": "FACT",
  "expected": "ABSTAIN",
  "left_source_ref": "document-a#section-or-page",
  "right_source_ref": "document-b#section-or-page",
  "reviewer": "reviewer-role",
  "reviewed_at": "2026-12-14T10:00:00Z",
  "annotation_rationale": "Reason for the human label."
}
```

The example is a schema illustration, not a real reviewed case.

## Strict admission check

Before treating a corpus as human-reviewed, run:

```bash
PYTHONPATH=src python -m scc_core.project_memory_contradiction_evaluation \
  path/to/corpus.json --require-human-review
```

The strict check requires every case to contain non-empty `left_source_ref`,
`right_source_ref`, `reviewer`, `reviewed_at`, and `annotation_rationale`; the review
timestamp must be ISO 8601 with an explicit timezone offset. This is a metadata-completeness check only. It does not
authenticate the reviewer, verify the cited source, or establish label truth.

## Persistent human review queue

The queue is implemented by
`scc_core.project_memory_contradiction_review.ProjectMemoryContradictionReviewQueue`.
It uses the SCC SQLite database and requires the core `projects` table to exist.

A pair is created as `PENDING_REVIEW` with both statements stored verbatim,
their original categories, and independent source references. A reviewer can
record exactly one terminal label: `CONFLICT`, `NO_CONFLICT`, or `ABSTAIN`.
The case and its lifecycle events are append-only. Review does not modify
project memory or accept/reject memory candidates.

Example:

```python
from scc_core.project_memory_contradiction_review import (
    ProjectMemoryContradictionReviewQueue,
)

queue = ProjectMemoryContradictionReviewQueue("data/scc.sqlite3")

case = queue.create_case(
    project_id="project-id",
    left_content="Exact statement copied from source A.",
    right_content="Exact statement copied from source B.",
    left_category="FACT",
    right_category="FACT",
    left_source_ref="source-a.pdf#page=4",
    right_source_ref="source-b.md#heading=deployment",
)

reviewed = queue.review_case(
    project_id="project-id",
    case_id=case.case_id,
    expected="ABSTAIN",
    reviewer="reviewer-role",
    annotation_rationale="The two statements may refer to different system versions.",
)

corpus = queue.export_reviewed_corpus(
    project_id="project-id",
    corpus_version="project-contradictions-v1",
)
```

Only reviewed cases are exported. Export validates the strict human-review
metadata contract and currently caps a single export at 100 cases. The queue
does not verify that source references resolve to authentic documents; that
remains a source-ingestion and review responsibility. The exported JSON can be
written by the calling application and evaluated with
`--require-human-review`.
