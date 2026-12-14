# SCC — Canonical Domain Data Model

Estado: modelo lógico inicial. No es esquema físico ni migración SQL.

## 1. Reglas

- SCC posee el modelo canónico.
- Cada entidad tiene identificador estable.
- Relaciones proyecto/plan/tarea/operación/agente/evidencia explícitas.
- Cambios críticos de estado generan eventos auditables.
- Proyectos quedan aislados por autorización y consultas.
- Datos del runtime son referencias/observaciones, no autoridad.
- Índice semántico derivado y reconstruible.

## 2. Entidades y campos conceptuales

| Entidad | Campos esenciales |
|---|---|
| Tenant | id, name, status |
| Actor | id, type, identity_ref, status |
| Project | id, tenant_id, name, description, repository_refs, status |
| ProjectConstraint | id, project_id, kind, value, source, version |
| Objective | id, project_id, parent_id, description, priority, status |
| Plan | id, project_id, revision, status, created_by, approved_at |
| Deliverable | id, plan_id, description, acceptance_spec, status |
| Task | id, project_id, plan_id, parent_id, title, description, status, priority, risk, due_at |
| TaskDependency | predecessor_task_id, successor_task_id, dependency_type |
| AgentProfile | id, version, role, capabilities, policy_profile |
| AgentInstance | id, profile_id, project_id, runtime_ref, status |
| Assignment | id, task_id, agent_instance_id, assigned_by, status |
| ModelProvider | id, provider_type, endpoint_ref, capabilities, status |
| ModelProfile | id, provider_id, model_ref, resource_profile, context_limit |
| Approval | id, operation_id, policy_decision_id, scope, approver_id, expires_at, status |
| Operation | id, project_id, task_id, actor_id, idempotency_key, status, runtime_ref, started_at, ended_at |
| RuntimeEvent | id, operation_id, provider_event_id, sequence, type, payload_digest, occurred_at |
| Decision | id, project_id nullable, title, rationale, status, supersedes_id, source_refs |
| MemoryItem | id, scope, project_id nullable, kind, content_ref, provenance, confidence, review_status |
| Artifact | id, project_id, operation_id, storage_ref, media_type, size, digest |
| EvidenceReceipt | id, project_id, task_id, operation_id, verdict, manifest_ref, digest, created_at |
| TestRun | id, project_id, task_id, commit_ref, command_ref, exit_code, result, started_at, ended_at |
| AuditEvent | id, actor_id, action, resource_type, resource_id, decision, timestamp, trace_id |

## 3. Invariantes

1. project_id no se deriva de texto libre después de aceptar la operación.
2. Una tarea pertenece a un solo proyecto.
3. Las dependencias no forman ciclos.
4. Clave idempotente única dentro de su ámbito.
5. Aprobación vinculada a operación y alcance concretos.
6. DONE requiere criterios satisfechos y evidencia.
7. Decisión sustituida no se borra; se conserva supersedes_id.
8. Memoria indica origen, fecha y revisión.
9. Evento repetido no aplica efectos dos veces.
10. Artefacto valida digest antes de considerarse íntegro.
11. Eliminación lógica no elimina auditoría ni recibos.
12. Memoria global no hereda permisos de proyectos.

## 4. Estados de dominio

Project: ACTIVE, PAUSED, ARCHIVED, BLOCKED.

Plan: DRAFT, PROPOSED, APPROVED, ACTIVE, SUPERSEDED, COMPLETED, CANCELLED.

Task: BACKLOG, READY, ASSIGNED, IN_PROGRESS, BLOCKED, WAITING_APPROVAL, WAITING_INPUT, IN_REVIEW, DONE, FAILED, CANCELLED.

Approval: PENDING, APPROVED, REJECTED, EXPIRED, REVOKED, CONSUMED.

Evidence verdict: PASS, FAIL, INCOMPLETE, NOT_RUN, BLOCKED.

Los estados operativos de Operation se definen en SCC_RUNTIME_ADAPTER_CONTRACT.md. No equivalen al estado final de tarea.

## 5. Memoria y procedencia

MemoryItem registra source_type (user, repository, tool, runtime, model, test, external_document), source_ref, created_by, review_status (unverified, accepted, rejected, superseded), confidence opcional, validez temporal y project_id. El texto generado por un modelo no se convierte automáticamente en conocimiento verificado.

## 6. Transacciones y consistencia

- Aceptación de operación + reserva idempotente: transacción atómica.
- Recepción de evento + cursor: transacción atómica.
- Cambio de estado + evento de auditoría: transacción atómica.
- Cierre de tarea + recibo de evidencia: transacción atómica.
- Llamada remota al runtime no forma parte de transacción ACID local: usar outbox/inbox y reconciliación.

## 7. Retención y backup

Las políticas diferencian memoria editable, logs operativos, auditoría y evidencia. Backups incluyen base canónica, manifiestos y referencias a artefactos; la restauración se prueba periódicamente.

## 8. Fuera de alcance

No prescribe ORM, motor vectorial, embeddings, particionamiento físico ni migraciones. Esas decisiones requieren medir el caso de uso y fijar requisitos operativos.
