# SCC — Project Status

Fecha de actualización: 2026-12-14.

Repositorio: YvanCastilloQuezada/SCC
Base de arquitectura: architecture/scc-master-architecture
Rama de implementación: feat/f1-scc-core-foundation

## Estado general

F0 documental consolidado en PR #5 (abierto, no fusionado).
F1 tiene una primera fundación de código en esta rama. No es todavía un vertical slice integrado ni validado.

## Decisiones vigentes

- SCC es el producto independiente y autoridad canónica.
- Project Director Core se incorpora como SCC Director.
- Cayu 0.27.0 es el runtime seleccionado para la primera integración controlada.
- LangGraph queda como referencia comparativa, no como runtime paralelo.
- SQLite es la persistencia inicial prevista.
- Clientes externos deben utilizar API/MCP de SCC, no saltarse gobernanza hacia Cayu.

## Código incorporado en esta rama

- Modelos de dominio para proyectos, tareas y operaciones.
- SQLiteStore con esquema inicial, claves foráneas, WAL, sincronización FULL y eventos de auditoría.
- Persistencia de proyectos, tareas y operaciones.
- Idempotencia por proyecto y clave; conflicto si el digest de la solicitud cambia.
- Máquina de estados de operación con transiciones restringidas.
- SCCService con autorización antes del dispatch.
- Denegaciones de autorización registradas en auditoría.
- RuntimeAdapter neutral y frontera Cayu inyectable.
- CayuRuntimeAdapter falla de forma cerrada si no existe transporte configurado.
- Pruebas unittest para persistencia, idempotencia, autorización, correlación, timeout incierto y estados terminales.

## Lo que NO está terminado

- Verificación live del transporte Cayu 0.27.0 en el servidor local: pendiente.
- Recepción/replay de eventos Cayu y reconciliación tras reinicio.
- Aprobaciones persistentes y motor de políticas real.
- Estado de tareas y criterios de aceptación.
- Outbox/inbox transaccional.
- API REST/MCP.
- Memoria y planificación.
- Sandbox.
- Pruebas ejecutadas en entorno objetivo y recibos de evidencia.
- Integración end-to-end.

## Validación

El código y las pruebas fueron incorporados al repositorio remoto. No se ha ejecutado Python ni unittest en el servidor local del usuario desde esta sesión. El código incluye pruebas del transporte HTTP con respuestas simuladas, pero la suite completa permanece NOT_RUN hasta recibir evidencia de ejecución. La integración contra un servidor Cayu real también permanece NOT_RUN.

## Siguiente objetivo

Verificar la suite en el entorno local, corregir defectos, y después implementar el transporte Cayu 0.27.0 contra interfaces upstream confirmadas. No activar ejecución real antes de eso.
