# SCC–Cayu Adapter Contract

> **Implementación vigente (2026-12-19):** el destino de integración es CAYU
> 0.28.0 mediante IPC Unix local. El contenido conceptual restante de este
> documento define responsabilidades y garantías; no debe interpretarse como
> un esquema HTTP nativo de CAYU.

## Binding vigente: CAYU 0.28.0

- Repositorio ejecutor: `YvanCastilloQuezada/SCC-CAYU`, rama
  `feature/opc-agent-catalog-v1`.
- Cliente SCC: `src/scc_core/cayu_ipc.py`.
- Constructor: `src/scc_core/cayu_native_integration.py`.
- Política restringida: `src/scc_core/cayu_opportunity_policy.py`.
- Verificación de evidencia: `src/scc_core/cayu_evidence_verifier.py`.
- Gateway CAYU: `cayu-app/integrations/ipc_server.py`.
- Worker CAYU: tipo de tarea `scc.opportunity.evaluate`.

### Protocolo y correlación

SCC envía `submit_task`, consulta `inspect_task` y recupera el artefacto
publicado mediante `read_artifact`. La identidad de inspección no se acepta
del runtime: el cliente SCC la resuelve desde su propia tabla de operaciones
usando `runtime_execution_id`. Si no existe una correlación única, la
consulta falla cerrada.

El digest de la operación es el calculado por
`SQLiteStore.digest_operation_request` sobre
`project_id`, `task_id`, `actor_id`, `action` y `payload`. CAYU verifica
el mismo contrato antes de crear la tarea. No se debe sustituir por un digest
calculado únicamente sobre el objeto interno `request`.

El gateway local usa Unix socket, `SO_PEERCRED`, UID permitido y permisos
0600. SCC y CAYU deben ejecutarse bajo el mismo UID. Esto delimita por cuenta
del sistema operativo, no por proceso; para producción se requiere una cuenta
de servicio dedicada. No se debe exponer el socket por red.

### Artefactos y presupuesto

CAYU publica el dossier en su ArtifactStore y devuelve un recibo con
`artifact_id`, `content_digest_sha256` y `dossier_digest_sha256`. SCC
recupera los bytes mediante `read_artifact`, verifica identidad, tamaño,
metadatos y vuelve a calcular ambos digests. El gateway limita actualmente
la transferencia a 512 KiB por artefacto.

El workflow registra uso por paso para `strategic`, `technical`,
`financial`, `red_team` e `integrator`. SCC solo liquida una reserva de
tokens cuando todos los pasos informan uso medido y
`unmeasured_model_calls=0`. La política reserva tokens, no coste monetario:
no hay una tarifa local configurada. Si el uso no puede medirse, la
reconciliación no debe liquidar la reserva.

### Autorización y habilitación

`OpportunityEvaluationPolicy` solo permite `opportunity.evaluate`, valida
la forma del payload y reserva un límite total explícito de tokens. Requiere
un callback `authorization_ref_verifier` conectado a
`ExecutionGovernanceStore` mediante
`build_execution_authorization_verifier`. El registro de preaprobación se
vincula a proyecto, plan publicado, tarea, principal, digest canónico de la
solicitud, acción permitida, vencimiento y techo de tokens. Sin coincidencia,
ante revocación o error de lectura, la decisión es DENY. No sustituirlo por
un callback permisivo.

`build_native_cayu_scc_integration` conserva
`execution_enabled=False` y `DenyByDefaultExecutionPolicy` como valores
predeterminados. El despliegue 0.28.0 dispone de un ejemplo explícito de ejecución dual-GPU
en `examples/run_dual_gpu_opportunity.py`. El host todavía debe cualificar
inferencia real, consumo medido, concurrencia, recuperación y aislamiento de
servicio. El PR del cliente SCC sigue sin fusionarse.

---

**Estado:** IMPLEMENTACIÓN CORE DISPONIBLE — PENDIENTE DE CUALIFICACIÓN E2E EN EL DESPLIEGUE
**Componente:** SCC-Cayu Adapter
**Responsabilidad:** traducir órdenes gobernadas de SCC a operaciones de ejecución Cayu.

---

## 1. Propósito

El adaptador es la única frontera autorizada entre la gobernanza SCC y el
runtime Cayu.

No es un segundo Project Director, no planifica proyectos y no aprueba
entregables. Su función es traducir, validar, despachar y reconciliar
operaciones de ejecución.

## 2. Autoridad y límites

### SCC

SCC es responsable de:

- Autorizar la operación.
- Identificar el proyecto y su fase.
- Definir el objetivo y alcance.
- Seleccionar la capacidad permitida.
- Establecer límites y restricciones.
- Aprobar los recursos.
- Definir el criterio de aceptación.
- Determinar si el resultado se acepta.

### Adaptador

El adaptador es responsable de:

- Validar el contrato de entrada.
- Comprobar la autorización SCC.
- Generar o validar operation_id.
- Traducir la operación a una tarea Cayu.
- Aplicar límites técnicos.
- Registrar la correspondencia entre IDs.
- Consultar el estado de ejecución.
- Recuperar y reconciliar resultados.
- Entregar evidencias a SCC.

### Cayu

Cayu es responsable de:

- Registrar y procesar tareas.
- Ejecutar sesiones y agentes.
- Gestionar workers cuando SCC los habilite.
- Producir eventos y resultados.
- Gestionar sus mecanismos internos de persistencia y recuperación.

Cayu no determina la aceptación del proyecto.

## 3. Flujo de ejecución

    1. SCC genera una orden.
    2. SCC verifica autorización.
    3. Governed Dispatch entrega la orden al adaptador.
    4. El adaptador valida el contrato.
    5. El adaptador verifica operation_id.
    6. El adaptador registra la intención de despacho.
    7. El adaptador crea o recupera la tarea Cayu.
    8. Cayu procesa la tarea cuando exista un worker autorizado.
    9. El adaptador consulta el estado.
   10. El adaptador recupera resultado y evidencias.
   11. SCC ejecuta verificación independiente.
   12. SCC acepta, rechaza o solicita reconciliación.

## 4. Contrato lógico de entrada

La siguiente estructura es un contrato conceptual de SCC.
No representa un esquema nativo de Cayu.

    {
      "contract_version": "1.0",
      "operation_id": "uuid",
      "project_id": "scc-project-id",
      "phase_id": "phase-id",
      "authorization": {
        "approval_id": "approval-id",
        "approved_by": "scc-authority",
        "scope": ["capability-name"]
      },
      "task": {
        "type": "registered-cayu-task-type",
        "objective": "objective",
        "input": {}
      },
      "execution_policy": {
        "timeout_seconds": 300,
        "max_attempts": 2,
        "allowed_tools": [],
        "workspace_id": "workspace-id"
      },
      "acceptance": {
        "criteria_id": "criteria-id",
        "verification_required": true
      }
    }

### Campos obligatorios

- contract_version.
- operation_id.
- project_id.
- phase_id.
- authorization.approval_id.
- authorization.scope.
- task.type.
- task.objective.
- task.input.
- acceptance.criteria_id.

Los límites técnicos deben tener valores explícitos y límites máximos
definidos por SCC.

No se debe aceptar una operación sin identidad, autorización y alcance.

## 5. Traducción a Cayu

La integración conocida de Cayu expone un contrato de creación de tareas:

    POST /api/tasks

    {
      "operation_id": "operation-id",
      "type": "registered-task-type",
      "input": {}
    }

Respuesta documentada:

    {
      "task_id": "cayu-task-id"
    }

Consulta de estado:

    GET /api/tasks/{task_id}

Listado de tipos:

    GET /api/task-types

Estas rutas deben confirmarse contra el artefacto exacto instalado antes
de implementar el adaptador.

El adaptador debe mantener una relación persistente:

    SCC operation_id
          |
          v
    Cayu task_id
          |
          v
    Cayu execution/session identity
          |
          v
    SCC result/evidence record

No asumir que todos los campos conceptuales de SCC existen en Cayu.

## 6. Idempotencia

operation_id identifica una operación lógica de SCC.

Reglas:

1. Una misma operación no puede producir tareas duplicadas por un reintento.
2. El adaptador debe consultar su registro antes de crear una tarea.
3. Si existe una correspondencia confirmada, debe reutilizarla.
4. Si el resultado del despacho es ambiguo, no debe crear otra tarea a ciegas.
5. El estado ambiguo debe conservarse hasta reconciliarse.
6. Una nueva ejecución intencional requiere una nueva identidad y autorización.

La garantía de idempotencia debe probarse. No se presupone por el nombre
del campo operation_id.

## 7. Máquina de estados del adaptador

Estados propuestos:

| Estado | Significado |
|---|---|
| RECEIVED | Orden recibida |
| VALIDATING | Validación de contrato |
| REJECTED | Orden inválida o no autorizada |
| READY | Orden autorizada y lista |
| DISPATCHING | Despacho iniciado |
| SUBMITTED | task_id confirmado |
| RUNNING | Ejecución activa |
| SUCCEEDED | Cayu informa ejecución completada |
| FAILED | Cayu informa fallo |
| CANCEL_REQUESTED | Cancelación solicitada |
| CANCELLED | Cancelación confirmada |
| UNKNOWN | Resultado de operación no determinable |
| RECONCILIATION_REQUIRED | Se necesita reconciliación |
| VERIFIED | SCC verificó el resultado |
| ACCEPTED | SCC aceptó el entregable |
| REJECTED_RESULT | SCC rechazó el resultado |

SUCCEEDED no equivale a VERIFIED ni a ACCEPTED.

## 8. Tratamiento de fallos

### Error antes del despacho

- No crear tarea.
- Registrar el rechazo.
- Devolver el motivo a SCC.

### Error durante el despacho

- Consultar el registro local.
- Consultar Cayu cuando sea posible.
- No repetir automáticamente si no se conoce el resultado.
- Pasar a UNKNOWN cuando no exista confirmación.

### Error de ejecución

- Recuperar el estado de Cayu.
- Registrar el error.
- Evaluar reintento según política aprobada.
- No ampliar el alcance por iniciativa del agente.

### Desconexión después de enviar una tarea

Este es un escenario crítico.

El adaptador no debe interpretar la falta de respuesta como prueba de que
la tarea no fue creada.

Debe consultar la correspondencia y reconciliar la operación antes de
intentar otro despacho.

### Cancelación

La cancelación requiere contrato específico y pruebas.

No declarar CANCELLED hasta contar con confirmación verificable de que
la ejecución dejó de producir efectos.

## 9. Seguridad

1. El token de operador Cayu no debe exponerse a agentes ni modelos.
2. Las credenciales deben mantenerse fuera de los inputs de tareas.
3. El adaptador debe usar el mínimo privilegio disponible.
4. Los endpoints deben estar restringidos a una red confiable.
5. No registrar tokens ni secretos en logs.
6. Toda herramienta debe estar permitida explícitamente.
7. Las acciones peligrosas necesitan aprobación SCC.
8. No confiar en ToolPolicy como sustituto de aislamiento del sistema operativo.
9. No ejecutar código no confiable en LocalRunner sin aislamiento adecuado.
10. El workspace debe limitar rutas y operaciones permitidas.

## 10. Presupuesto

Separar:

- Presupuesto global del proyecto: SCC.
- Presupuesto de fase: SCC.
- Presupuesto de operación: SCC.
- Límites de ejecución y consumo: adaptador y Cayu.

Un límite técnico de Cayu no sustituye el control financiero del proyecto.

El adaptador no puede aumentar límites por decisión del agente.

## 11. Evidencias

Cada operación debe producir un expediente trazable con:

- operation_id.
- project_id.
- phase_id.
- approval_id.
- Cayu task_id.
- Identidad de la versión de Cayu.
- Fecha de recepción y despacho.
- Estado final observado.
- Eventos relevantes.
- Referencias a artefactos.
- Resultado de verificación SCC.
- Decisión de aceptación.

Las evidencias deben permitir reconstruir qué se autorizó, qué se ejecutó
y qué se aceptó.

## 12. Contrato de salida

Estructura conceptual:

    {
      "contract_version": "1.0",
      "operation_id": "operation-id",
      "cayu_task_id": "cayu-task-id",
      "execution_status": "SUCCEEDED",
      "reconciliation_status": "CONFIRMED",
      "artifacts": [],
      "evidence": [],
      "verification": {
        "status": "PENDING",
        "criteria_id": "criteria-id"
      },
      "acceptance": {
        "status": "NOT_ACCEPTED"
      }
    }

La salida de Cayu debe normalizarse antes de incorporarse al expediente SCC.

## 13. Pruebas contractuales obligatorias

| ID | Prueba | Resultado esperado |
|---|---|---|
| CT-01 | Orden sin autorización | REJECTED |
| CT-02 | operation_id duplicado | No crea segunda tarea |
| CT-03 | Despacho confirmado | Persiste task_id |
| CT-04 | Desconexión durante despacho | UNKNOWN y reconciliación |
| CT-05 | Reinicio del adaptador | Recupera correspondencia |
| CT-06 | Tarea fallida | Error trazable |
| CT-07 | Reintento autorizado | Respeta identidad y política |
| CT-08 | Cancelación | No declara cancelación prematura |
| CT-09 | Herramienta no permitida | Bloqueo |
| CT-10 | Límite excedido | Bloqueo |
| CT-11 | Resultado sin evidencia | No acepta |
| CT-12 | Resultado correcto | Verificación SCC independiente |
| CT-13 | Cambio de versión Cayu | Requiere nueva cualificación |
| CT-14 | Acceso no autorizado al token | No expone credenciales |
| CT-15 | Resultado ambiguo | No crea ejecución duplicada |

## 14. Criterios de aceptación del adaptador

El adaptador no se considera terminado hasta que:

- Todos los tests contractuales obligatorios pasan.
- No existe ruta de ejecución que omita la autorización SCC.
- La idempotencia está demostrada.
- Los fallos ambiguos se reconcilian.
- La persistencia sobrevive al reinicio.
- Los límites y permisos se aplican.
- La identidad de Cayu es reproducible.
- Los resultados se verifican independientemente.
- La suite de regresión SCC permanece verde.

## 15. Estado de implementación

| Elemento | Estado |
|---|---|
| Contrato Cayu 0.28.0: task-types / tasks / task detail | VERIFICADO EN CÓDIGO FUENTE |
| Transporte HTTP SCC-Cayu | IMPLEMENTADO |
| CayuRuntimeAdapter | IMPLEMENTADO |
| Factory de integración SCC | IMPLEMENTADA; ejecución deshabilitada por defecto |
| Despacho gobernado desde SCCService/API | IMPLEMENTADO; requiere principal confiable y permiso |
| Persistencia SCC operation ↔ intent ↔ Cayu task | IMPLEMENTADA |
| Reintento de ACK perdido con mismo operation_id | IMPLEMENTADO Y PROBADO CON RUNTIME CONTROLADO |
| Bloqueo efectivo de DENY | PROBADO |
| Worker Cayu subordinado | HANDLER ENTREGADO; NO INSTALADO NI INICIADO |
| Reconciliación con evidencia | ADAPTADOR EXISTENTE; requiere evidence_verifier de confianza |
| Pruebas contra servidor Cayu real | PENDIENTES EN EL ENTORNO DE DESPLIEGUE |
| Integración productiva | NO AUTORIZADA |

**Estado global: CORE_IMPLEMENTED — DEPLOYMENT_E2E_PENDING.**

La prueba local ejecutada sobre el paquete SCC validó 50 pruebas de seis módulos.
No equivale a una ejecución E2E contra el servidor y worker Cayu instalados en el equipo de despliegue.
