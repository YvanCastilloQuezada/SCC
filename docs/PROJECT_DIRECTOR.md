# SCC Project Director — planning kernel

Status: deterministic DAG planning and persistent objective/plan revision storage are implemented. API integration and execution scheduling remain pending.

## Responsibility boundary

SCC owns objective interpretation, task decomposition, dependency validation, prioritization, plan versioning, readiness decisions and completion verification.

Cayu receives only an authorized execution unit. It does not own SCC's canonical plan or decide whether an SCC project is complete.

## Implemented: dependency planner

Module: \`scc_core.planning\`

- \`PlannedTask\`: task ID, dependency IDs and priority (0–100).
- \`DependencyPlanner.build\`: validates unique IDs, dependency existence, self-dependencies, duplicate dependencies and priority bounds.
- Deterministic topological ordering and parallel execution waves.
- \`ready_tasks\`: returns tasks whose dependencies are all explicitly completed.

Ordering within a wave is priority descending, then task ID ascending. Priority never overrides dependency constraints.

## Implemented: persistent Project Director storage

Module: \`scc_core.project_director\`

- \`ProjectDirectorStore\` shares the SCC SQLite database without changing the existing F1 schema version.
- Separate \`director_meta\` schema version prevents silent schema drift.
- Objectives are project-scoped and persist across store/process reconstruction.
- Plan revisions are numbered independently per objective.
- Plan tasks must be existing SCC tasks belonging to the objective's project.
- Dependency edges are persisted with composite foreign keys and self-edge rejection.
- DAG validation occurs before persistence; plan creation is transactional.
- Publication changes a draft revision to \`PUBLISHED\`; publication is idempotent.
- SQLite triggers reject updates/deletes to published revisions and changes to their task/dependency rows.
- Prior revisions remain available when a later revision is created.
- Objective and plan lifecycle events are written to SCC's audit event table.

The storage API currently supports objective creation/list/read, draft revision creation, publication, revision read and task/dependency reconstruction. It does not yet expose these operations through the WSGI API.

## Safety semantics

- A dependency cycle is rejected; the planner does not guess a way around it.
- Missing dependencies and cross-project task references are rejected.
- A task is not marked completed by the planner or storage layer.
- Readiness is not authorization. SCC governance must still approve execution.
- Readiness is not execution. A worker/runtime must still run the task.
- Runtime success is not project completion. SCC must verify acceptance criteria and evidence.
- Published plans are immutable; changes require a new revision.

## Not implemented yet

- API endpoints for objective and plan lifecycle.
- Draft editing workflow and explicit plan validation/approval policy.
- Replanning and impact analysis when tasks change.
- Multi-agent assignment and capacity/resource constraints.
- Durable execution-wave scheduling, leases and recovery.
- Acceptance criteria, evidence receipts and independent verification.
- Runtime reconciliation before any retry or redispatch.

## Next implementation sequence

1. Add authenticated API endpoints for objective and plan inspection/publication.
2. Define draft revision editing as a controlled replacement/new-revision workflow.
3. Add plan approval policy and acceptance criteria.
4. Design durable execution-wave claims, leases and restart reconciliation before dispatch.
