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


## Detector-to-review staging

`scc_core.project_memory_contradiction_staging.ProjectMemoryContradictionStager`
connects the read-only detector to the persistent human review queue. It loads
only current project memories and `PROPOSED` candidates, runs the existing
detector, resolves each finding to the exact stored statement and its registered
source reference, then creates a `PENDING_REVIEW` case. Candidate references
include the candidate ID and, when available, the first
`document_text_chars` evidence range. Memory references use the registered
source link when present and otherwise retain the memory item's recorded
`source_ref`.

Example:

```python
from scc_core.project_memory_contradiction_staging import (
    ProjectMemoryContradictionStager,
)

stager = ProjectMemoryContradictionStager("data/scc.sqlite3")
result = stager.stage_project(project_id="project-id")
print(result.findings_count, result.staged_count, result.existing_count)
```

Staging is read-only with respect to source memory and candidate lifecycle. It
does not accept/reject candidates, edit memories, infer labels, or run an LLM.
Repeated sequential runs skip exact previously staged pairs. A versioned SHA-256
identity and a project-scoped unique index also prevent duplicate insertion when
multiple staging workers race. Source references are preserved metadata, not
proof that an external document remains available or authentic.


### Atomic duplicate prevention

The review-case table includes an additive `identity_key` column and a partial
unique index on `(project_id, identity_key)`. The staging service derives the
key as SHA-256 over a canonical JSON representation of the project, both exact
statements, categories, and source references. The version field in that
representation allows a future identity scheme to be introduced without
silently changing the meaning of existing keys.

`create_case_if_absent` performs the lookup and insert inside
`BEGIN IMMEDIATE`, while the unique index is the final database-level
constraint. Concurrent staging attempts for the same project and exact pair
therefore resolve to one persisted case. Older cases created before this
migration retain a null identity key; the stager's existing-pair scan continues
to recognize those legacy cases. This identity is directional: swapping left
and right statements is a distinct pair identity.

## Structured contradiction-case evidence

The review queue now has a separate append-only evidence registry in
`project_contradiction_case_evidence`. It records one immutable evidence
descriptor per case side (`LEFT` or `RIGHT`) without changing the existing
case identity, source-reference strings, labels, or review events.

Each descriptor can preserve the exact registered source revision
(`source_id`, SHA-256 `content_digest`, media type and source reference) and,
when the ingestion pipeline supplied document-level coordinates, the
`document_text_chars` range and extracted evidence text. Offsets are Unicode
character offsets in the versioned extracted-text representation, not byte
offsets, PDF page coordinates, or visual DOCX positions.

Provenance status is explicit:

- `DOCUMENT_RANGE_RESOLVED`: exact registered source revision and document-text
  character range are present.
- `SOURCE_REVISION_ONLY`: exact registered source revision is known, but no
  document range is asserted.
- `LEGACY_UNRESOLVED`: historical/manual reference only; no source revision is
  claimed.

Staging records evidence independently from case creation. Repeated staging is
idempotent for each side and can enrich an older case that predates the evidence
registry. A side cannot be rebound to different provenance; conflicts are
reported rather than silently overwritten. Evidence rows are append-only and
project-scoped. The registry stores metadata and extracted evidence text only;
it does not store document bytes, prove external availability, or authenticate
the truth of a source.

## Ingestion-to-claim lineage

A second append-only table, `project_contradiction_evidence_lineage`, links a
case-side evidence record to the exact candidate and immutable document
ingestion receipt that produced it. It preserves:

- the evidence record identifier;
- origin record type and candidate identifier;
- ingestion receipt identifier;
- exact pipeline version;
- extraction rule identifier and extractor version, when present.

The link is created during contradiction staging only when the candidate is
listed in the receipt's immutable `candidate_ids_json` for the same project
and source revision. A manually proposed candidate without an ingestion receipt
is not assigned a fabricated ingestion lineage; its source/evidence metadata
remains available without that stronger claim.

Lineage insertion is idempotent per project/evidence record. A repeated request
returns the original lineage when all origin fields match and raises a conflict
when a different origin is proposed. The lineage table is append-only and uses
project-scoped foreign keys. It records the extraction pipeline identity; it
does not prove the original file is still stored or independently validate its
contents.
