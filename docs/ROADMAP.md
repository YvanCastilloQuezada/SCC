# SCC — Roadmap

## F0 — Arquitectura y calificación tecnológica
Estado: documentación consolidada en PR #5, pendiente de revisión/fusión.
- Autoridad y límites de SCC.
- Contratos, modelo lógico y aceptación.
- Calificación de Cayu y límites conocidos.

## F1 — Runtime Adapter y primer vertical slice
Estado: fundación inicial de código en PR de implementación; NOT_RUN en pruebas hasta validar en entorno.
- [x] Modelos iniciales de proyecto, tarea y operación.
- [x] Persistencia SQLite y eventos de auditoría.
- [x] Claves idempotentes y digest de solicitud.
- [x] Máquina de estados restringida.
- [x] Puerto RuntimeAdapter neutral.
- [x] Frontera Cayu fail-closed sin transporte inventado.
- [x] Autorización previa y denegación por defecto.
- [x] API WSGI inicial autenticada para operaciones SCC (sin servidor de despliegue).
- [x] Consultas paginadas de proyectos, tareas y operaciones.
- [ ] Ejecutar y corregir suite unittest en entorno objetivo.
- [ ] Verificar interfaces reales Cayu 0.27.0.
- [x] Implementar transporte Cayu concreto contra el contrato fuente 0.27.0.
- [ ] Verificar transporte contra servidor Cayu real.
- [ ] Recepción/replay de eventos y reconciliación.
- [ ] Recuperación tras reinicio sin reenvío ciego.
- [ ] Recibo de evidencia SCC.
Salida: tarea autorizada ejecutada mediante Cayu y reconciliada por SCC con evidencia persistente.

## F2 — SCC Core y modelo canónico
- [x] Planificador DAG determinista en memoria: orden topológico, ondas paralelas y readiness.
- [x] Rechazo de dependencias ausentes, duplicadas, autorreferencias y ciclos.
- [ ] Persistir objetivos, revisiones de planes y dependencias.
- [ ] API de planificación y scheduler durable.
- Proyectos, objetivos, planes, tareas y dependencias.
- Actores, permisos y aprobaciones persistentes.
- Estado canónico y transiciones.
- Eventos y auditoría transaccional.

## F3 — Memory & Planning
- Memoria global y por proyecto.
- Procedencia, revisión y decisiones.
- Recuperación contextual.
- Planes versionados y replanificación.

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

Una fase no se considera terminada por documentación, carpetas o mocks. Requiere implementación, pruebas y evidencia reproducible. NOT_RUN, BLOCKED y UNKNOWN no son PASS.
