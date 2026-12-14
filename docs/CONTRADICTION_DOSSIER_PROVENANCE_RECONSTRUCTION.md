# Contradiction Dossier / Provenance Reconstruction

## Purpose

`ProjectMemoryContradictionDossier.get_dossier(project_id, case_id)` builds a read-only, project-scoped reconstruction of one contradiction review case. It does not create lineage, repair missing relationships, infer document identity, assign labels, or mutate memory and review state.

The service opens the existing SQLite database in read-only/query-only mode and reads the case and its provenance in one SQLite read transaction.

## Reconstructed sections

- **Case identity:** exact left/right statements, categories, source references, and case creation metadata.
- **Evidence:** one immutable evidence record per side, including provenance status, source revision ID, SHA-256 digest, media type, extracted text and character offsets where recorded.
- **Source revision:** resolved only when the evidence source ID, source reference and digest match the registered source revision in the same project.
- **Candidate and ingestion:** candidate-to-ingestion lineage, immutable ingestion receipt, pipeline version, extraction rule and extractor version.
- **Accepted memory:** accepted memory item, candidate acceptance lineage and the exact human ACCEPTED lifecycle event, including reviewer note when present.
- **Contradiction review:** complete ordered event history, including PENDING_REVIEW and the final REVIEWED label, reviewer, timestamp and rationale.
- **Chronological timeline:** normalized read-only events for candidate recording, ingestion completion, memory acceptance and contradiction review, ordered by parsed UTC timestamp. Events retain their original timestamp strings and side association where applicable.

Each side reports explicit statuses. Missing evidence is `MISSING`; legacy evidence without resolvable origin remains `LEGACY_UNRESOLVED`; sections that do not apply are `NOT_APPLICABLE`. A dossier is `RESOLVED` only when both sides have evidence and matching source revisions and the case has a recognized review state. Otherwise it is `PARTIAL`.

## Evidence and coordinate limits

Offsets are character offsets in the extracted text coordinate space recorded by ingestion. They are not PDF page numbers, bounding boxes, visual coordinates, or offsets into original binary bytes. SCC stores source metadata and a digest, not the original document bytes. The dossier therefore cannot reopen or visually verify a source document unless a separate artifact store is integrated later.

A SHA-256 match proves byte identity relative to the recorded digest; it does not prove authenticity, authorship, authority, or truth. Reviewer labels and reviewer strings are recorded human input; this subsystem does not authenticate reviewer identity.

## Explicit non-goals

- No automatic contradiction classification or review decision.
- No repair or backfill of absent lineage.
- No inference from matching text, filenames, source references, timestamps, or hashes alone.
- No cross-project lookup.
- No writes, migrations, status changes, or execution actions during dossier retrieval.

## API

```python
from scc_core.project_memory_contradiction_dossier import (
    ProjectMemoryContradictionDossier,
)

dossier = ProjectMemoryContradictionDossier(database_path).get_dossier(
    project_id=project_id,
    case_id=case_id,
)
```

The result is an immutable `ContradictionDossier` with `case`, ordered `sides`, `review_events`, chronological `timeline`, `review_status`, and `completeness`.
