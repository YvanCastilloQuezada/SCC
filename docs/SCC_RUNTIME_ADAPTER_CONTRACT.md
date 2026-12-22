# SCC Runtime Adapter Contract

Versión: 0.1.0-draft. Estado: especificación inicial pendiente de implementación y conformidad. Runtime único: CAYU 0.28.0 mediante IPC Unix nativo gobernado por SCC.

## 1. Objetivo y principios

Definir una frontera estable entre SCC y runtimes de agentes. El adaptador aplica correlación, validación, traducción, políticas de reintento, observabilidad y reconciliación; no es un proxy transparente.

1. SCC conserva autoridad canónica.
2. Toda operación tiene operation_id e idempotency_key.
3. Toda operación se vincula a project_id, task_id y actor_id.
4. El runtime nunca recibe más permisos que los concedidos por SCC.
5. Solicitud y resultado se registran en SCC.
6. Eventos pueden repetirse o llegar fuera de orden.
7. No se presupone exactly-once; se usa entrega al menos una vez, idempotencia y reconciliación.
8. UNKNOWN y errores nunca se convierten en éxito.
9. No se expone la API nativa del runtime a clientes SCC.
10. Sustituir runtime no modifica dominio ni memoria canónica.

## 2. Identidad y correlación

Cada solicitud porta: contract_version, operation_id, idempotency_key, project_id, task_id, plan_id, plan_revision, actor_id, actor_type, agent_profile_id, agent_profile_version, policy_decision_id, created_at, deadline_at, trace_id y límites de recursos.

Los identificadores SCC no se reemplazan por IDs del runtime. Se conserva relación runtime_execution_id ↔ operation_id.

## 3. Puerto lógico

- capabilities(): versión de adaptador/runtime, capacidades declaradas y límites. Declarar capacidad no equivale a validarla.
- submit_execution(request): valida contrato, autorización y límites; crea/recupera operación idempotente; inicia ejecución.
- get_execution(operation_id): estado normalizado, timestamps, resultado parcial y causa de bloqueo/fallo.
- request_cancel(operation_id, reason): distingue CANCEL_REQUESTED de CANCELLED.
- request_pause(operation_id, reason): solo cuando esté soportado; distingue solicitud de confirmación.
- resume_execution(operation_id, resume_token): reanuda tras comprobar autorización vigente.
- list_events(operation_id, cursor): recuperación desde cursor estable y relectura segura.
- health(): disponibilidad sin iniciar tareas.

## 4. Estados normalizados

ACCEPTED, QUEUED, RUNNING, WAITING_APPROVAL, WAITING_INPUT, PAUSE_REQUESTED, PAUSED, CANCEL_REQUESTED, CANCELLED, SUCCEEDED, FAILED, TIMED_OUT, INTERRUPTED, UNKNOWN.

SUCCEEDED indica que el runtime terminó; no significa que la tarea SCC esté DONE. UNKNOWN obliga a reconciliar antes de reintentar efectos inciertos. Las transiciones inválidas se rechazan y registran.

## 5. Eventos

Envelope: event_id, event_type, event_version, operation_id, runtime_execution_id, sequence/cursor, occurred_at, received_at, payload y payload_digest.

Tipos iniciales: execution.accepted, execution.started, execution.progress, tool.call.requested, tool.call.started, tool.call.completed, tool.call.failed, approval.required, input.required, execution.paused, execution.resumed, execution.cancelled, execution.interrupted, execution.completed y execution.failed.

El adaptador deduplica por event_id o secuencia/cursor estable. Registra evento y cursor antes de aplicar efectos al estado SCC.

## 6. Aprobaciones y permisos

SCC autoriza antes del dispatch. La aprobación identifica actor, proyecto, tarea, herramienta/acción, recurso/ámbito, parámetros o digest, expiración, usos permitidos y versión de política. Una aprobación genérica de acceso total no es válida. Cambios materiales invalidan la aprobación anterior. El runtime puede añadir controles, nunca ampliar autorización SCC.

## 7. Idempotencia y efectos

- Misma idempotency_key y mismo payload: devolver operación existente.
- Misma clave y payload distinto: conflicto.
- Operación y clave se registran atómicamente en SCC.
- Tras timeout/desconexión, consultar y reconciliar antes de reintentar.
- Efectos externos no idempotentes requieren deduplicación específica.
- No prometer exactly-once cuando solo existe entrega/reintento.

## 8. Recuperación

Al reiniciar SCC: cargar operaciones no terminales; consultar runtime por runtime_execution_id; releer eventos desde último cursor confirmado; deduplicar; aplicar eventos faltantes; marcar UNKNOWN si el estado no puede determinarse; exigir decisión SCC antes de reanudar, cancelar o replanificar. No reenviar automáticamente operaciones con efectos inciertos.

## 9. Artefactos y errores

SCC valida ubicación, integridad, tamaño, tipo y pertenencia de artefactos antes de incorporarlos. No confía en rutas arbitrarias del runtime.

Categorías de error: AUTHENTICATION, AUTHORIZATION, VALIDATION, RATE_LIMIT, CAPACITY, PROVIDER_UNAVAILABLE, TIMEOUT, CANCELLED, CONFLICT, NOT_FOUND, INTEGRITY, SANDBOX, INTERNAL, UNKNOWN. Cada error incluye retryable, safe_to_retry, source, code, mensaje redactado, operation_id y evidencia. retryable no significa seguro de repetir.

## 10. Seguridad y compatibilidad

Credenciales fuera del repositorio; TLS al cruzar límites de red; autenticación de servicio limitada; allowlist de endpoints/herramientas; timeout y límites de tamaño; redacción de secretos; validación de payloads/versiones; callbacks autenticados.

Contrato con SemVer. Cambios incompatibles incrementan major. El adaptador declara contract_version, adapter_version, runtime_name, runtime_version y capability_profile. Capacidad opcional no soportada debe reportarse, nunca simularse.

## 11. Pruebas de conformidad

1. Submit válido y consulta.
2. Repetición idempotente.
3. Misma clave con payload distinto.
4. Denegación antes del dispatch.
5. Timeout tras submit y reconciliación.
6. Eventos duplicados/fuera de orden.
7. Reinicio del adaptador durante ejecución.
8. Runtime no disponible.
9. Cancelación solicitada frente a confirmada.
10. UNKNOWN sin reejecución ciega.
11. Digest incorrecto de artefacto.
12. Normalización de error sin perder causa.
13. Compatibilidad de versión.
14. Aislamiento entre proyectos.

## 12. No objetivos

El adaptador no decide planes, no administra memoria de proyecto, no aprueba operaciones, no determina terminación de entregables y no reemplaza el Evidence Engine de SCC.
