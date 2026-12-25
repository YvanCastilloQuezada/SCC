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

- La fuente normativa de las nueve etapas es `SCC-CAYU/00-SCC-CAYU-REFINAL.md`, secciones 6.1 y 18.4. Los identificadores técnicos están centralizados en `scc_core/lifecycle_stages.py` como `LIFECYCLE_STAGE_IDS`; la rama SCC-CAYU `feat/scc-lifecycle-context-assembler-20261223` los consume desde `lifecycle_context.py` (commit `b14462a5be423f911a33bd8b364700952eeaef5d`).
- SCC incorpora el mismo contrato en `src/scc_core/lifecycle_stages.py`. No se creó un segundo ciclo ni se modificaron las etapas numéricas de Ruta A/B.
- `QualityDirectorStore.record_assessment` admite ahora `lifecycle_stage_id` opcional, validado contra los nueve IDs. Conserva `lifecycle_stage` original como etiqueta histórica y no transforma registros antiguos.
- La migración QCID de esquema v1 a v2 agrega la columna nullable `lifecycle_stage_id` y un índice. La inspección, alteración, creación del índice y actualización de versión se serializan dentro de `BEGIN IMMEDIATE`; ante cualquier error se ejecuta rollback. No reescribe evaluaciones existentes. La lectura de `assess_gate` usa el identificador canónico cuando recibe uno de los nueve IDs y mantiene la consulta histórica exacta para etiquetas antiguas.
- `ProjectDirectorStore.create_baseline_revision` valida `lifecycle_stage_id` cuando se proporciona. Se conserva el campo histórico/requerido `stage_id`; no se fuerza una reinterpretación de baselines ya persistidos.
- Se añadieron pruebas para persistencia de ID canónico, evaluación QCID por etapa canónica, rechazo de IDs desconocidos, migración de una base QCID v1 preservando la etiqueta histórica, validación de ID canónico en baselines Project Director, consulta de QCID por Copilot scoped y contrato exacto de nueve IDs (aceptación/rechazo de códigos de ruta y gates) y rollback ante versión QCID no soportada. En los cuatro archivos de pruebas afectados hay 30 funciones `test_` definidas. Los tests Python no se han ejecutado en este entorno; la prueba de migración está escrita, pero su resultado todavía no está acreditado.
- Las etiquetas QCID históricas (`DISCOVERY`, `VALIDATION`, `TESTING`, `ARCHITECTURE`, `RELEASE`) permanecen intactas. No se ha definido un mapeo semántico automático entre ellas y las nueve etapas generales.
- QCID sigue siendo consultivo: aporta evidencia y recomendaciones; no autoriza ejecución ni acepta entregables.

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


- **Corrección de reconciliación (2026-12-25):** la consulta del worker incluía intenciones `SUBMITTED` con identidad CAYU persistida, pero `claim_reconciliation` solo aceptaba `UNKNOWN` y `RECONCILING`. Eso impedía reclamar una ejecución normal cuyo submit devolvió `QUEUED`/`RUNNING` (persistida como `SUBMITTED`). Se amplió la admisión de claims a `SUBMITTED`, manteniendo la exigencia de identidad externa y el lease/fencing transaccional. Se añadió una prueba que crea una intención real en estado `SUBMITTED`, reclama su readback y comprueba que un segundo worker no puede reclamarla mientras el lease está activo. Prueba escrita, no ejecutada.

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
| Fuente normativa y catálogo técnico de nueve etapas | Implementados en ambos repositorios | Catálogo rector en SCC-CAYU y réplica SCC con test de igualdad exacta; sincronización entre repositorios requerida |
| QCID/Project Director con ID canónico | Implementado en rama | Campo nullable y validación; migración v1→v2 y pruebas nuevas aún no ejecutadas |

## Próximas integraciones, sin duplicar componentes

1. Conectar eventos/estado de tareas CAYU al plan publicado de SCC para que Project Director registre avance, bloqueos, desvíos, hitos y dependencias.
2. Añadir política explícita de escalamiento: el Project Director recomienda pausa/reasignación/replanificación; SCC conserva la aprobación de cambios de alcance, presupuesto y baseline.
3. Conectar perfiles administrativos OPC a las capacidades SCC existentes de presupuesto, aprobación, auditoría y reportes, sin crear un ERP paralelo ni conceder permisos por nombre de rol.
4. Cerrar la admisión nativa CAYU 0.28.0 y ejecutar E2E con worker, artefacto, recibo, readback, retry y replay conflictivo.
5. Ejecutar pruebas QCID/Project Director y migración de base v1→v2 contra el HEAD final; verificar que las evaluaciones históricas sigan consultándose y que los nuevos registros canónicos se consulten por ID.
6. Ejecutar CI contra el HEAD final de cada PR antes de elevar cualquier estado a PASS.

## Regla de estado

Código presente, test existente, CI PASS, E2E real y producción activa son estados distintos. No convertir NOT_RUN, UNKNOWN, BLOCKED o evidencia de un SHA anterior en PASS del HEAD actual. No fusionar ni activar workers por efecto de esta actualización documental.

- **Reconciliación y leases (2026-12-25):** se añadió `renew_reconciliation_claim`, que amplía un lease `RECONCILING` únicamente si estado, propietario, fencing token y expiración siguen vigentes. El token no cambia. El adapter renueva justo antes de la lectura remota del artefacto y falla cerrado si perdió el claim. El launcher exige que el lease supere el timeout HTTP de CAYU por al menos 10 segundos. Se añadieron pruebas de renovación, rechazo de worker/token incorrectos, rechazo de lease vencido y renovación antes de leer artefacto. Pruebas escritas, no ejecutadas.

- **Atomicidad de liquidación (2026-12-25):** `BudgetLedger.reconcile_execution` actualiza intención, reserva y ambos eventos de auditoría dentro de una sola transacción SQLite. Se añadió una prueba de fallo inducido que hace abortar la inserción del evento presupuestario y verifica que tanto la intención como la reserva permanecen en `RECONCILING`/`UNKNOWN` y que no queda evento de liquidación de gobierno. La prueba está escrita, no ejecutada. La ruta idempotente existente compara estado terminal, identidad CAYU, digest de evidencia, uso real y digest de liquidación; una repetición divergente se rechaza.

- **Brecha de correlación Snapshot/recibo identificada (2026-12-25):** la especificación `docs/SCC_PROJECT_CONTEXT_SNAPSHOT_V1.md` exige que el recibo y la evidencia enlacen `snapshot_id` y `snapshot_digest` con la autorización y la operación exactas. La implementación actual de `verify_cayu_opportunity_evidence` valida autorización, `intent_id`, `request_digest`, runtime, artefacto, dossier y uso, pero no recibe ni recupera el `OperationRequest` persistido ni verifica `snapshot_id`/`snapshot_digest` contra el Snapshot canónico. El digest de request no sustituye esa verificación explícita. Por tanto, no se declara cerrada la correlación Snapshot→recibo→evidencia. La corrección debe recuperar la solicitud persistida mediante el vínculo durable operación↔intención, validar su digest y extraer el Snapshot exacto; después debe exigir que CAYU devuelva ambos campos en result/receipt/artifact y que coincidan con el Snapshot persistido. No añadir un segundo almacén ni otra autorización. **No se han ejecutado pruebas para esta auditoría.**

- **Snapshot/recibo vinculado al reconciliador (2026-12-25):** el reconciliador recupera la OperationRequest persistida desde `dispatch_operation_links`, valida su digest mediante `SQLiteStore`, recupera el Snapshot inmutable por `snapshot_id` y verifica igualdad canónica entre el Snapshot embebido y el registro persistido, además de proyecto/plan/tarea/principal/idempotency key. El verificador exige `snapshot_id` y `snapshot_digest` en el contexto de la tarea, resultado, recibo, metadatos del artefacto y dossier; ambos se incluyen en el digest de evidencia liquidado. Se añadieron pruebas de rechazo ante sustitución del digest del recibo y alteración del Snapshot. Estas pruebas están escritas pero no ejecutadas. El contrato CAYU 0.28.0 debe emitir esos campos en todas las ubicaciones exigidas; hasta verificarlo con pruebas contra el runtime real no se afirma compatibilidad E2E.

- **Verificación estática posterior:** la ruta de producción del worker ahora inyecta `PersistedSnapshotResolver` sobre la DB canónica; el resolver usa el vínculo durable operación↔intención, rehidrata y valida la `OperationRequest`, recupera el Snapshot inmutable y compara el objeto embebido con el persistido. La verificación de tarea/recibo/artefacto/dossier y el digest de evidencia incorporan Snapshot ID/digest. Pruebas nuevas de sustitución del digest y Snapshot alterado escritas. No se han ejecutado pruebas Python ni E2E con CAYU 0.28.0; su emisión efectiva de esos campos sigue siendo una condición de compatibilidad pendiente de verificación.
