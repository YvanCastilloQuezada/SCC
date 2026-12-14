# SCC — Architecture Overview

Este documento es una vista resumida. La especificación normativa está en [SCC_MASTER_ARCHITECTURE.md](SCC_MASTER_ARCHITECTURE.md), el contrato de runtime en [SCC_RUNTIME_ADAPTER_CONTRACT.md](SCC_RUNTIME_ADAPTER_CONTRACT.md) y el modelo lógico en [SCC_DOMAIN_DATA_MODEL.md](SCC_DOMAIN_DATA_MODEL.md).

## Autoridad

SCC es la autoridad sobre proyectos, objetivos, tareas, planes, estados, permisos, memoria, decisiones y evidencias. Los proveedores externos ejecutan capacidades delegadas; no redefinen el estado canónico.

## Capas

1. SCC Copilot e interfaces: ChatGPT, UI, CLI, API y MCP.
2. SCC Core: Director, Project Intelligence, Planning Engine, Agent Factory, Memory & Knowledge, Governance, Model Gateway y Evidence Engine.
3. SCC Runtime Adapter: contrato estable, traducción, correlación, idempotencia, eventos y recuperación.
4. Execution Providers: Cayu como runtime seleccionado para la primera integración controlada; modelos y herramientas mediante adaptadores.
5. Persistent Data: estado canónico y evidencia propiedad de SCC.

## Flujo

Cliente → API/MCP SCC → Director → contexto y plan → gobernanza → Agent Factory → Runtime Adapter → proveedor de ejecución → verificación SCC → actualización transaccional → resultado.

## Responsabilidades no delegables

SCC conserva la identidad de proyectos, decisiones aprobadas, permisos, criterios de aceptación, estado oficial y recibos de evidencia. Un SUCCEEDED del runtime no significa DONE de la tarea SCC.

## Persistencia

SQLite es la dirección inicial, con migraciones, transacciones, backup y recuperación probada. PostgreSQL se considerará cuando exista necesidad demostrable. El índice semántico es derivado y nunca la fuente de verdad.

## Runtime

Cayu 0.27.0 fue seleccionado para la primera integración controlada detrás del adaptador. La calificación local focalizada no equivale a certificación de producción ni a integración SCC terminada.

## Seguridad

Mínimo privilegio, autorización antes del dispatch, aprobación explícita para operaciones sensibles y aislamiento verificable para código no confiable. No se presume que Docker por sí solo constituye sandbox seguro.

## Evolución

Implementar vertical slices verificables. No crear carpetas o módulos vacíos que aparenten capacidades existentes.
