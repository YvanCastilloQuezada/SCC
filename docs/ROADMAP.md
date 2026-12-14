# SCC — Roadmap

## F0 — Arquitectura y calificación tecnológica
- Congelar autoridad y límites del dominio SCC.
- Documentar contratos, datos y aceptación.
- Calificar Cayu y sus dependencias.
- Delimitar riesgos de aislamiento y operación.
- Cerrar decisión tecnológica con evidencia.
Salida: arquitectura aprobada y runtime seleccionado con límites explícitos.

## F1 — Runtime Adapter y primer vertical slice
- Contrato y adaptador Cayu.
- Identidad/correlación de operaciones.
- Submit, status, eventos, cancelación y recuperación soportada.
- Idempotencia, reconciliación y errores normalizados.
- Primer flujo real de tarea autorizada y recibo SCC.
Salida: pruebas de conformidad y persistencia después de reinicio.

## F2 — SCC Core y modelo canónico
- Proyectos, objetivos, planes, tareas y dependencias.
- Actores, permisos y aprobaciones.
- Estado canónico y transiciones.
- Eventos y auditoría transaccional.
Salida: operaciones de dominio persistentes y aisladas.

## F3 — Memory & Planning
- Memoria global y por proyecto.
- Procedencia, revisión y decisiones.
- Recuperación contextual.
- Planes versionados y replanificación.
Salida: recuperar contexto correcto desde proceso nuevo.

## F4 — SCC Director y Agent Factory
- Interpretación de objetivos.
- Descomposición y priorización.
- Selección/creación de perfiles.
- Asignación, supervisión y bloqueo.
Salida: dirección de tareas con políticas y aceptación explícitas.

## F5 — Model Gateway y fábricas de ingeniería
- Enrutamiento de modelos/proveedores.
- Code Factory y Git Factory.
- Workspace y herramientas controladas.
- Pruebas y revisión independiente.
Salida: cambio de software verificable.

## F6 — Browser y Desktop Agents
- Playwright MCP.
- Adaptador de escritorio Linux.
- Permisos, límites y evidencias de acciones.
Salida: automatización web/escritorio controlada.

## F7 — Evidence, Security y Recovery
- Recibos, hashes y auditoría.
- Sandbox y límites comprobados.
- Aprobaciones y revocación.
- Pruebas de fallo, reinicio y recuperación.
Salida: criterios de seguridad y evidencia superados.

## F8 — Copilot, API/MCP y Dashboard operativo
- Integración bidireccional con clientes.
- Contexto y herramientas del Copilot.
- Dashboard de estado real.
- Operación autónoma supervisada.
Salida: ciclo integral repetible desde interfaz externa.

## Regla de avance

Una fase no se considera terminada por crear documentos, carpetas o mocks. Requiere implementación, pruebas y evidencia reproducible. La secuencia puede ejecutar trabajo documental en paralelo, pero no declarar dependencias satisfechas sin pruebas.
