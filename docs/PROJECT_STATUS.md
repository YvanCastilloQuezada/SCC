# SCC — Project Status

Fecha de actualización: 2026-12-25 (Perú).

Repositorio: YvanCastilloQuezada/SCC  
Rama de referencia de esta actualización: `integration/qcid-snapshot-governance-reconciliation-20261225`  
PR de integración QCID/Snapshot: #23 (abierto, draft; no fusionado).  
HEAD revisado: `55347a7513db21648bc682e0d4c9470ada0f7c50`.  
La existencia de código en esta rama no implica que esté desplegado ni activo en producción.

## Modelo de autoridad

- **SCC** conserva la autoridad administrativa y de gobierno: identidad, ACL, objetivos, baseline aprobada, planes publicados, autorizaciones, límites, presupuesto, auditoría, reconciliación y aceptación.
- **CAYU 0.28.0** es el motor operativo. SCC no delega en CAYU la decisión de autorizar.
- **Project Director** es la función de control del proyecto: mantiene baseline y plan versionados, orden de tareas y dependencias. No es el Agent Director del catálogo OPC ni el worker de CAYU.
- **Agent Director / Agent Selector** diseña o selecciona el equipo de agentes; no sustituye el control del Project Director.
- **Copilot** acompaña al propietario y expone contexto/estado. **QCID** verifica calidad y mejora. Ninguna de estas funciones reemplaza el seguimiento de ruta del Project Director.

## Capacidades encontradas en código

### Project Director y planificación

- `ProjectDirectorStore` persiste objetivos, revisiones de baseline, aprobaciones de baseline y revisiones de plan.
- Las revisiones publicadas son inmutables.
- El baseline exige ruta A/B, etapa, alcance, requisitos, restricciones, riesgos, dependencias, roles requeridos, criterios de aceptación y presupuesto.
- El plan persiste tareas, dependencias, orden topológico y ondas.
- `GovernedDispatchCoordinator` valida que el plan esté publicado, que la tarea pertenezca al plan y que sus dependencias estén completadas antes del despacho.
- Esto acredita control de precondiciones de ejecución. No acredita todavía un monitor transversal de hitos/cronograma que detecte automáticamente toda desviación y ordene replanificación.

### Gobierno de ejecución y despacho

- `ExecutionGovernanceStore` conserva autorizaciones e intents de despacho, expiración/revocación, claims, leases y fencing.
- `GovernedDispatchCoordinator` compone los stores existentes; no crea una segunda autoridad de autorización.
- El despacho puede consumir una autorización preaprobada vinculada al digest exacto, en lugar de crear una autorización duplicada.
- La idempotencia vincula operación, intent, proyecto, clave y digest; una reutilización conflictiva debe rechazarse.
- La política predeterminada es deny-by-default y la ejecución permanece deshabilitada por defecto.
- El presupuesto se reserva y liquida mediante `BudgetLedger`; el estado UNKNOWN conserva reservas hasta disponer de evidencia terminal verificable.

### Snapshot y reconciliación

- Snapshot v1 proyecta registros SCC aprobados en un contexto inmutable con digest.
- La rama #22 incorpora reconciliación de oportunidad, verificación de artefacto/recibo, uso medido y correlación con autorización, intent y ejecución.
- La evidencia debe verificarse antes de liquidar presupuesto o cerrar la ejecución.
- El informe `docs/PHASE3-TECHNICAL-VALIDATION.md` registra una ejecución CI anterior: 201 pruebas y 5 subtests, además de compilación y F821. Esa evidencia corresponde al SHA indicado dentro del informe, no debe atribuirse automáticamente al HEAD actual.
- El informe identifica como brecha de aceptación el límite de admisión nativo CAYU 0.28.0 y el E2E real SCC → CAYU → worker → recibo durable → readback SCC, incluidos replay ambiguo y conflicto.

### QCID y correspondencia del ciclo de vida

- `QualityDirectorStore` persiste evaluaciones por `project_id` y `lifecycle_stage`, hallazgos, verificaciones independientes, verificaciones de mitigación y propuestas de mejora.
- `assess_gate(project_id, gate)` consulta por igualdad exacta entre `gate` y `lifecycle_stage`. No existe normalización ni resolución de alias en esta capa.
- `ProjectDirectorStore.create_baseline_revision` exige `stage_id` no vacío, pero no valida ese valor contra un catálogo compartido de etapas.
- En el código y pruebas inspeccionados aparecen valores QCID como `DISCOVERY`, `VALIDATION`, `TESTING`, `ARCHITECTURE` y `RELEASE`. Estos ejemplos demuestran uso de etiquetas técnicas, no una correspondencia completa con las nueve etapas operativas.
- La fuente documental canónica localizada es `YvanCastilloQuezada/SCC-CAYU:00-SCC-CAYU-REFINAL.md`, sección 6.1 y sección 18.4 (rama de consolidación documental `docs/single-source-of-truth-20261225`, commit `ce4a93e38aeb11e1405022a1ff39880f10b9beb2`). Define las nueve etapas:
  1. Recepción y continuidad.
  2. Investigación y clasificación.
  3. Definición.
  4. Planificación.
  5. Preparación del encargo.
  6. Ejecución.
  7. Supervisión y verificación.
  8. Aceptación y entrega.
  9. Replanificación y continuidad.
- La misma fuente mapea las 14 etapas del estándar de fábrica sobre Ruta A, Ruta B y el ciclo general. No son ciclos alternativos ni nueve motores: son niveles de proceso relacionados.
- La inspección de `packages/scc_governance/src/scc_core/lifecycle_context.py` en SCC-CAYU, rama `feat/scc-lifecycle-context-assembler` (commit `38b1c36af30085695f4c4c7e5ae572f43567e8f2`), localizó el conjunto técnico de nueve IDs `LIFECYCLE_STAGE_IDS`: `RECEPCION_CONTINUIDAD`, `INVESTIGACION_CLASIFICACION`, `DEFINICION`, `PLANIFICACION`, `PREPARACION_ENCARGO`, `EJECUCION`, `SUPERVISION_VERIFICACION`, `ACEPTACION_ENTREGA`, `REPLANIFICACION_CONTINUIDAD`.
- `LifecycleContextAssembler.assemble` valida `stage_id` contra ese conjunto y rechaza valores no canónicos. La prueba `test_rejects_noncanonical_stage_id` cubre el rechazo de un identificador no reconocido.
- `LifecycleGovernanceService` conserva contratos de Ruta A (etapas numéricas 1–10) y Ruta B (1–7). Esos números pertenecen a la ruta seleccionada; no reemplazan los nueve IDs generales.
- Por tanto, ya existe un catálogo técnico de nueve etapas en la línea SCC-CAYU de lifecycle context. La brecha no es la ausencia absoluta de catálogo: es que la rama SCC que contiene QCID/Project Director no demuestra todavía consumo del mismo contrato ni mapeo validado de sus valores históricos a esos IDs.
- Los valores QCID históricos de pruebas (`DISCOVERY`, `VALIDATION`, `TESTING`, `ARCHITECTURE`, `RELEASE`) no son miembros de `LIFECYCLE_STAGE_IDS`; no deben reinterpretarse ni migrarse automáticamente.
- No crear un segundo catálogo. La integración debe absorber/reutilizar `LIFECYCLE_STAGE_IDS` como única fuente y adaptar QCID/Project Director mediante un mapper explícito, conservando compatibilidad histórica y pruebas.
- QCID mantiene carácter consultivo: sus resultados no autorizan ejecución, no modifican baselines ni aceptan entregables.

## Capacidades administrativas SCC y límites

El catálogo OPC de SCC-CAYU contiene perfiles de CEO, Chief of Staff, COO, CFO, Contabilidad/Controller y Administración. Esto acredita perfiles declarados en el catálogo, no que estén conectados como workflows administrativos operativos dentro de SCC.

No se debe afirmar que SCC ya dispone de contabilidad general, pagos, compras, tesorería, conciliación bancaria o ejecución contractual. La integración debe limitarse a gobierno de presupuestos, límites, aprobaciones, trazabilidad y registros hasta que existan módulos y pruebas específicos. Los actos financieros/contractuales externos requieren autorización humana y de SCC según política.

## CI verificada (evidencia histórica)

- HEAD validado: `472e54c6d5acb698e6d8f8a9fd43fff8b7f338e4`.
- GitHub Actions run: [51726440191](https://github.com/YvanCastilloQuezada/SCC/actions/runs/51726440191).
- Workflow: `Tests`; conclusión: **SUCCESS**.
- Job `authority, native CAYU IPC, dual-GPU policy and evidence`: **SUCCESS**.
- Este run corresponde al HEAD indicado arriba y valida el job de autoridad, IPC nativo, política dual-GPU y evidencia.
- No sustituye la aceptación E2E real de admisión y worker CAYU, que sigue identificada como brecha.

## Estado de aceptación

| Área | Estado respaldado | Límite |
|---|---|---|
| Objetivos, baseline y plan versionado | Implementado en rama | No equivale a seguimiento automático integral |
| Dependencias y readiness | Implementado en rama | Requiere eventos/estado actual de ejecución |
| Autorización e intent durable | Implementado en rama | Validar el HEAD actual con CI |
| Idempotencia y autorización única | Tests presentes | Validar el HEAD actual con CI |
| Budget ledger y reconciliación | Implementados en rama | Evidencia real de CAYU y medición verificable |
| Snapshot y digest | Implementados en rama | Readback E2E real pendiente |
| Admisión nativa CAYU 0.28.0 | Brecha identificada | Contrato host soportado pendiente |
| Worker CAYU y recibo durable | No acreditado por el E2E actual | Ejecutar E2E real |
| Project Director como monitor transversal de hitos/plazos | Parcial | Faltan contrato/eventos/alertas y pruebas explícitas |
| Fuente normativa y catálogo técnico de nueve etapas | Localizados | `00-SCC-CAYU-REFINAL.md` y `LIFECYCLE_STAGE_IDS` en lifecycle context SCC-CAYU |\n| Consumo del catálogo canónico por QCID/Project Director SCC | No acreditado | La rama QCID no importa ni valida `LIFECYCLE_STAGE_IDS`; falta mapper y compatibilidad histórica |
| Perfiles administrativos OPC conectados a SCC | Catálogo presente | Enlace runtime y workflows administrativos no acreditados |

## Próximas integraciones, sin duplicar componentes

1. Conectar eventos/estado de tareas CAYU al plan publicado de SCC para que Project Director registre avance, bloqueos, desvíos, hitos y dependencias.
2. Añadir política explícita de escalamiento: el Project Director recomienda pausa/reasignación/replanificación; SCC conserva la aprobación de cambios de alcance, presupuesto y baseline.
3. Conectar perfiles administrativos OPC a las capacidades SCC existentes de presupuesto, aprobación, auditoría y reportes, sin crear un ERP paralelo ni conceder permisos por nombre de rol.
4. Cerrar la admisión nativa CAYU 0.28.0 y ejecutar E2E con worker, artefacto, recibo, readback, retry y replay conflictivo.
5. Absorber/reutilizar `LIFECYCLE_STAGE_IDS` como contrato único en la integración SCC-CAYU; conectar QCID y Project Director mediante un mapper explícito, preservar etiquetas históricas y probar compatibilidad y rechazo de IDs desconocidos.
6. Ejecutar CI contra el HEAD final de cada PR antes de elevar cualquier estado a PASS.

## Regla de estado

Código presente, test existente, CI PASS, E2E real y producción activa son estados distintos. No convertir NOT_RUN, UNKNOWN, BLOCKED o evidencia de un SHA anterior en PASS del HEAD actual. No fusionar ni activar workers por efecto de esta actualización documental.
