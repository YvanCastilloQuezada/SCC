# SCC Project Director — planning kernel (initial)

Status: implemented as a deterministic, in-process planning primitive. Persistence and API integration are not implemented yet.

## Responsibility boundary

SCC owns objective interpretation, task decomposition, dependency validation, prioritization, plan versioning, readiness decisions and completion verification.

Cayu receives only an authorized execution unit. It does not own SCC's canonical plan or decide whether an SCC project is complete.

## Implemented: dependency planner

Module: `scc_core.planning`

- `PlannedTask`: task ID, dependency IDs and priority (0–100).
- `DependencyPlanner.build`: validates unique IDs, dependency existence, self-dependencies, duplicate dependencies and priority bounds.
- Deterministic topological ordering.
- Execution waves: tasks in one wave have no dependency on another task in that same wave and can be considered for parallel scheduling.
- `ready_tasks`: returns tasks whose declared dependencies are all in the caller-supplied completed set.

Ordering within a wave is priority descending, then task ID ascending. Priority does not override dependency constraints.

## Safety semantics

- A dependency cycle is rejected; the planner does not guess a way around it.
- Missing dependencies are rejected.
- A task is not marked completed by this planner.
- A task becomes ready only when every dependency ID is explicitly present in the completed set.
- Readiness is not authorization. SCC governance must still approve execution.
- Readiness is not execution. A worker/runtime must still run the task.
- Runtime success is not project completion. SCC must verify acceptance criteria and evidence.

## Not implemented yet

- Persisted objectives and versioned plans.
- Plan/task dependency tables and transactional plan publication.
- Replanning and impact analysis when tasks change.
- Multi-agent assignment and capacity/resource constraints.
- API endpoints for planning and plan inspection.
- Durable execution-wave scheduling, leases and recovery.
- Acceptance criteria, evidence receipts and independent verification.

## Next implementation sequence

1. Persist objective and plan revisions in SQLite.
2. Persist dependency edges with foreign keys and cycle validation inside a transaction.
3. Publish immutable plan revisions and retain prior revisions.
4. Add API endpoints to create, inspect and validate plans.
5. Add scheduler that claims only ready tasks after SCC authorization.
6. Add restart reconciliation before any retry or redispatch.
