# SCC — Roadmap

## F0 — Arquitectura y calificación tecnológica
Estado: documentación consolidada en PR #5, abierto y no fusionado.
- Autoridad y límites de SCC.
- Contratos, modelo lógico y aceptación.
- Calificación de Cayu y límites conocidos.

## F1 — Runtime Adapter y primer vertical slice
Estado: **fundación local validada; fase todavía abierta**.
- [x] Modelos iniciales de proyecto, tarea y operación.
- [x] Persistencia SQLite y eventos de auditoría.
- [x] Claves idempotentes y digest de solicitud.
- [x] Máquina de estados restringida.
- [x] Puerto RuntimeAdapter neutral.
- [x] Frontera Cayu fail-closed sin transporte inventado.
- [x] Autorización previa y denegación por defecto.
- [x] API WSGI inicial autenticada para operaciones SCC (sin servidor de despliegue).
- [x] Consultas paginadas de proyectos, tareas y operaciones.
- [x] Suite local: compilación y 35/35 pruebas unittest PASS en Python 3.14.4.
- [x] Transporte Cayu concreto implementado contra el contrato fuente 0.27.0.
- [ ] Verificar transporte contra servidor Cayu real.
- [ ] Recepción/replay de eventos y reconciliación.
- [ ] Recuperación tras reinicio sin reenvío ciego.
- [ ] Recibo de evidencia SCC.
Salida: tarea autorizada ejecutada mediante Cayu y reconciliada por SCC con evidencia persistente.

## F2 — SCC Core, Director y gobernanza de ejecución
Estado: planificación DAG y Project Director persistentes implementados parcialmente; gobernanza de ejecución especificada, aún no implementada.
- [x] Planificador DAG determinista: orden topológico, ondas paralelas y readiness.
- [x] Persistir objetivos, revisiones de planes y dependencias.
- [x] API autenticada para objetivos, revisiones, tareas de plan y publicación.
- [ ] Decisiones de autorización persistentes, expiración y revocación.
- [ ] Dispatch intents durables, leases y fencing tokens.
- [ ] Límites de concurrencia y presupuestos aplicados transaccionalmente.
- [ ] Reconciliación de ejecuciones inciertas y recuperación tras reinicio.
- [ ] Evidencia de ejecución y criterios de aceptación de tareas.
- [ ] API de gobernanza y pruebas de fallos/concurrencia.
- [ ] Worker opt-in, únicamente después de superar los controles anteriores.

## F3 — Memory & Knowledge
- Memoria global y por proyecto.
- Procedencia, revisión y decisiones.
- Recuperación contextual.
- Replanificación versionada.

## F4 — SCC Director y Agent Factory
- Interpretación de objetivos.
- Descomposición y priorización.
- Selección/creación de perfiles.
- Asignación, supervisión y bloqueo.

## F5 — Model Gateway y fábricas de ingeniería
- Enrutamiento de modelos/proveedores.
- Code Factory y Git Factory.
- Workspace y herramientas controladas.
- Pruebas y revisión independiente.

## F6 — Browser y Desktop Agents
- Playwright MCP.
- Adaptador de escritorio Linux.
- Permisos, límites y evidencias de acciones.

## F7 — Evidence, Security y Recovery
- Recibos, hashes y auditoría.
- Sandbox y límites comprobados.
- Aprobaciones y revocación.
- Pruebas de fallo, reinicio y recuperación.

## F8 — Copilot, API/MCP y Dashboard operativo
- Integración bidireccional con clientes.
- Contexto y herramientas del Copilot.
- Dashboard de estado real.
- Operación autónoma supervisada.

## Regla de avance

Una fase no se considera terminada por documentación, carpetas o mocks. Requiere implementación, pruebas y evidencia reproducible. NOT_RUN, BLOCKED y UNKNOWN no son PASS. Publicar un plan nunca equivale a autorizar su ejecución.
