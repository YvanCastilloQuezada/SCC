# SCC — Decision Log

## ADR-001 — SCC como autoridad central

Estado: Aprobado como principio arquitectónico.

SCC mantiene autoridad sobre proyectos, tareas, permisos,
memoria, estados y evidencias.

## ADR-002 — Integraciones mediante adaptadores

Estado: Aprobado.

Los proveedores externos deben conectarse mediante contratos
y adaptadores sustituibles.

## ADR-003 — Runtime

Estado: Pendiente de F0.

Cayu es candidato principal de evaluación.
LangGraph es alternativa comparativa.
No se declara integración ni selección definitiva.

## ADR-004 — Persistencia inicial

Estado: Aprobado como propuesta inicial.

SQLite para primera etapa. PostgreSQL se evaluará cuando
exista necesidad demostrable.

## ADR-005 — MCP y API

Estado: Aprobado como dirección arquitectónica.

SCC tendrá una capa propia de integración MCP/API.

## ADR-006 — ARKI-BRIDGE

Estado: No obligatorio.

Podrá utilizarse como adaptador de compatibilidad,
pero SCC no dependerá de él.

## ADR-007 — Seguridad de ejecución

Estado: Obligatorio.

La ejecución de código no confiable requiere aislamiento real.

## ADR-008 — Licencia del proyecto

Estado: Pendiente.

Apache-2.0 fue considerada como propuesta, pero no está aprobada.
No publicar un archivo LICENSE definitivo hasta resolverlo.

## Registro

Toda decisión futura debe indicar:
- Contexto.
- Opciones.
- Decisión.
- Justificación.
- Consecuencias.
- Evidencia.
