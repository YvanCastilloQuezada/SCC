# SCC — Project Status

Fecha de actualización: 2026-12-14.

Repositorio: YvanCastilloQuezada/SCC
Base de arquitectura: architecture/scc-master-architecture
Rama de implementación: feat/f1-scc-core-foundation

## Estado general

- F0: arquitectura documentada en PR #5, abierto y no fusionado.
- F1: fundación local validada con compilación PASS y 35/35 pruebas unittest PASS en Python 3.14.4. La fase permanece abierta porque falta validar Cayu real, reconciliación y recuperación.
- F2: planificación DAG y Project Director persistentes/API incorporados parcialmente. Gobernanza de ejecución especificada, todavía no implementada.
- PR #6 continúa abierto y no debe fusionarse sin instrucción expresa.

## Decisiones vigentes

- SCC es el producto independiente y autoridad canónica.
- Project Director Core se incorpora como SCC Director.
- CAYU 0.28.0 es el runtime seleccionado para la primera integración controlada.
- LangGraph queda como referencia comparativa, no como runtime paralelo.
- SQLite es la persistencia inicial.
- Clientes externos deben utilizar API/MCP de SCC, no saltarse gobernanza hacia Cayu.
- Publicar un plan no concede permiso de ejecución.
- No activar workers autónomos antes de implementar autorización persistente, dispatch intent, claims/leases, fencing, límites y reconciliación.

## Código incorporado en esta rama

- Modelos de dominio para proyectos, tareas y operaciones.
- SQLiteStore con esquema inicial, claves foráneas, WAL, sincronización FULL y eventos de auditoría.
- Persistencia de proyectos, tareas y operaciones.
- Idempotencia por proyecto y clave; conflicto si el digest de la solicitud cambia.
- Máquina de estados de operación con transiciones restringidas.
- SCCService con autorización antes del dispatch y denegaciones registradas.
- RuntimeAdapter neutral y CayuIPCTransport contra el contrato IPC nativo de CAYU 0.28.0.
- API WSGI inicial autenticada para proyectos, tareas y operaciones.
- Consultas paginadas y acotadas.
- Identidad API fijada a scc-api-service; no se confía en actor_id del cuerpo.
- CayuRuntimeAdapter falla de forma cerrada si no existe transporte configurado.
- Planificador DAG determinista: orden topológico, ondas paralelas y readiness.
- ProjectDirectorStore: objetivos, revisiones de planes, tareas y dependencias persistentes; publicación idempotente e inmutabilidad de revisiones publicadas.
- API para crear/listar objetivos, crear/listar planes, recuperar tareas de plan y publicar revisiones.
- Orden topológico persistido y restaurado al reabrir el almacén.
- Especificación de gobernanza de ejecución en docs/EXECUTION_GOVERNANCE.md.

## Validación local aportada por el usuario

Última ejecución en /home/arki/SCC, rama feat/f1-scc-core-foundation:
- Python 3.14.4.
- COMPILE_STATUS=PASS.
- 35 pruebas unittest ejecutadas.
- Ran 35 tests; OK.
- UNIT_TEST_STATUS=PASS.
- OVERALL_STATUS=PASS.
- Árbol de trabajo limpio según git status --short (sin salida).
- HEAD: 00b4a35 Fix plan revision publish route segment matching.

Esta evidencia valida compilación y pruebas unitarias locales. No demuestra integración contra un servidor Cayu real, despliegue supervisado, seguridad de producción ni recuperación end-to-end.

## Pendiente

- Verificación live del transporte CAYU 0.28.0.
- Recepción/replay de eventos Cayu y reconciliación tras reinicio.
- Autorizaciones persistentes, aprobaciones, expiración y revocación.
- Dispatch intents, claims, leases, fencing tokens y límites de concurrencia.
- Recuperación segura de ventanas de fallo sin reenvío ciego.
- Estado canónico de tareas y criterios de aceptación.
- Recibos de evidencia SCC.
- API desplegable con servidor/supervisor y configuración segura.
- MCP/API bidireccional para Copilot con identidad y permisos reales.
- Memoria y conocimiento persistentes.
- Sandbox y pruebas de límites.
- Integración end-to-end.

## Siguiente objetivo

Implementar la primera capa de Execution Governance como dominio persistente y transaccional. Mantener la ejecución externa desactivada hasta que las pruebas de autorización, idempotencia, leases, fencing, concurrencia, fallos y recuperación pasen. No modificar Cayu upstream.
