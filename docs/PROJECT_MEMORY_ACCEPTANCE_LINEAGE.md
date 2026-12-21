# Project Memory Candidate Acceptance Lineage

## Purpose

Candidate acceptance creates a durable, inspectable relationship between the human-reviewed proposal and the exact project-memory record produced by that decision.

The acceptance lineage is written by `ProjectMemoryCandidateStore._review()` in the same SQLite transaction that:

1. reads the still-`PROPOSED` candidate;
2. resolves its registered source revision;
3. inserts the immutable project-memory item;
4. inserts the candidate-to-source link;
5. appends the `ACCEPTED` lifecycle event; and
6. inserts the immutable acceptance-lineage record.

If any step fails, SQLite rolls back the complete acceptance. A candidate cannot remain accepted with its memory item or lineage missing.

## Recorded identity

Each `project_memory_candidate_acceptance_lineage` row records:

- project ID and candidate ID;
- exact memory ID created by this acceptance;
- registered source ID, source type, source reference and SHA-256 digest;
- exact `ACCEPTED` lifecycle event sequence;
- acceptance timestamp.

The database enforces project-scoped foreign keys, one lineage per candidate and memory, and append-only update/delete triggers. A validation trigger additionally checks that the source link, registered source revision and accepted event all match the lineage row.

The public read method is:

```python
lineage = candidates.get_acceptance_lineage(
    project_id=project_id,
    candidate_id=candidate_id,
)
```

A missing lineage raises `NotFoundError`. Rejected candidates do not receive acceptance lineage.

## Atomicity and retry behavior

Acceptance is a one-way lifecycle transition. Repeating `accept()` after acceptance continues to raise `ConflictError`; it does not create a second memory record or lineage row. A failure while writing lineage aborts the enclosing transaction, leaving the candidate `PROPOSED` and creating no memory item, source link, accepted event or lineage row.

## Evidence boundary

This record proves the internal SCC relationship among a candidate, its accepted memory item, the registered source revision, and the acceptance event. It does not independently prove that the source document is authentic, that its contents are true, or that the human reviewer had authority outside SCC.

Candidate extraction evidence and ingestion lineage remain separate records. Manual candidates may be accepted with acceptance lineage to their registered source, but this does not manufacture an ingestion receipt or extractor provenance.

No automated acceptance, Copilot memory write, or execution-runtime action is introduced by this feature.


## Continuity into contradiction review

When an accepted memory item later participates in a staged contradiction, SCC can now connect the contradiction-side evidence to the original acceptance record through the separate table `project_contradiction_memory_acceptance_lineage`.

The staging service records this link only when all of the following match exactly:

- the evidence belongs to the same project and identifies a registered source revision;
- the evidence source ID and SHA-256 digest match the source captured by the acceptance lineage;
- the accepted memory ID resolves to one immutable candidate-acceptance lineage;
- the acceptance lineage identifies the candidate and the exact memory item.

The resulting chain is:

`source revision → candidate → accepted memory → contradiction-side evidence → pending human review`

This is a separate relationship from ingestion/extractor lineage. Existing `project_contradiction_evidence_lineage` remains candidate-to-ingestion lineage; the new table does not overload its candidate foreign key or imply that a memory record is itself a candidate.

Legacy memories without candidate-acceptance lineage retain their source evidence where resolvable, but SCC does not fabricate an acceptance relationship. A source-only evidence record is not proof of candidate acceptance. The contradiction remains pending human review and no review label is assigned by staging.

## Copilot consumption boundary

SCC Copilot consumes accepted project-memory records as bounded, provenance-bearing historical context. It does not ingest its own conversation transcript into accepted memory, does not accept candidates, and does not convert model output or CAYU runtime output into project truth. The current retrieval implementation is lexical and bounded; consult [SCC Project Memory and Copilot Contract](SCC_PROJECT_MEMORY_AND_COPILOT_CONTRACT.md) for exact limits, source paths and gaps.

Project memory remains SCC-owned institutional knowledge. CAYU session/transcript/knowledge stores remain runtime-owned operational context. They are complementary, not duplicate stores. Runtime-derived learning must cross an explicit SCC ingestion and human-review/acceptance path before becoming canonical project memory.
