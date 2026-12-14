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

The evaluator preserves these optional fields in each case result. For a corpus
to be considered human-reviewed, every case must include both statement references plus the reviewer, timestamp,
and rationale. The evaluator currently validates their type and non-empty value when
provided; corpus governance must enforce completeness before publishing a
reviewed corpus.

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
`right_source_ref`, `reviewer`, `reviewed_at`, and `annotation_rationale`; the review timestamp
must parse as ISO 8601. This is a metadata-completeness check only. It does not
authenticate the reviewer, verify the cited source, or establish label truth.

